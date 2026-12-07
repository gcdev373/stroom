// Small formatting helpers (British English, en-GB dates).
import type { Finding } from './types';

export function when(iso: string | null | undefined): string {
  if (!iso) return '-';
  const date = new Date(iso);
  return date.toLocaleString('en-GB', { weekday: 'short', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
}

export function num(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '-';
  return value.toLocaleString('en-GB', { maximumFractionDigits: digits });
}

/** Seconds in plain words: "45 seconds", "21 minutes", "2.5 hours". */
export function duration(seconds: number): string {
  if (seconds < 90) return `${Math.round(seconds)} seconds`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} minutes`;
  return `${(seconds / 3600).toFixed(1)} hours`;
}

export function measureLabel(measure: string): string {
  return ({
    count: 'events',
    distinct_user: 'distinct users',
    distinct_device: 'distinct devices',
    distinct_object: 'distinct objects',
    receipt_delay_s: 'receipt delay (s)',
    distinct_port: 'distinct ports',
    distinct_host: 'distinct hosts',
    distinct_account: 'distinct accounts',
    new_command: 'commands never seen before',
    new_event_type: 'new event type',
    new_object: 'new object',
  } as Record<string, string>)[measure] ?? measure.replace(/_/g, ' ');
}

export function findingTitle(f: Finding): string {
  const action = f.action && f.action !== '*' ? ` · ${f.action}` : '';
  return `${f.entity}${action} · ${measureLabel(f.measure)}`;
}

export function findingSummary(f: Finding): string {
  if (f.kind === 'new_value') return `first seen ${when(f.bucket)} (${num(f.value)} events)`;
  if (f.kind === 'drift') return `drifting up: ${num(f.value, 1)}/day against ${num(f.expected, 1)} before`;
  const ratio = f.expected ? ` (${num(f.value / f.expected, 1)}×)` : '';
  return `${num(f.value)} against ~${num(f.expected)} expected${ratio} · ${f.grain === 'day' ? when(f.bucket).split(',')[0] : when(f.bucket)}`;
}
