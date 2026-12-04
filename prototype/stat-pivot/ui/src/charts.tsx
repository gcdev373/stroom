// Charts built with Observable Plot. The key one is the ghosted baseline: the learned normal band is drawn behind
// the actual series, with the outlier marked. Plot returns a DOM node, which these components mount.
import * as Plot from '@observablehq/plot';
import { useEffect, useRef } from 'react';
import type { Row, SeriesPoint } from './types';

function usePlot(build: (width: number) => Element | null, deps: unknown[]) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const host = ref.current;
    if (!host) return;
    const node = build(host.clientWidth || 720);
    host.replaceChildren();
    if (node) host.append(node);
    return () => host.replaceChildren();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return ref;
}

const toDate = (value: unknown) => new Date(String(value));

/** Actual series over the ghosted learned-normal band, the expected line, peer median and the outlier marker. */
export function BaselineChart({ points, highlight, label, height = 260 }: {
  points: SeriesPoint[]; highlight?: string | null; label: string; height?: number;
}) {
  const ref = usePlot((width) => {
    if (!points.length) return null;
    const data = points.map((p) => ({ ...p, date: toDate(p.bucket) }));
    const band = data.filter((p) => p.lower !== null && p.upper !== null);
    const outliers = data.filter((p) => p.upper !== null && p.value !== null && (p.value > (p.upper ?? Infinity)
      || p.value < (p.lower ?? -Infinity)));
    const marks: Plot.Markish[] = [
      Plot.areaY(band, { x: 'date', y1: 'lower', y2: 'upper', fill: 'var(--band)', fillOpacity: 0.55, curve: 'step-after' }),
      Plot.lineY(band, { x: 'date', y: 'expected', stroke: 'var(--expected)', strokeDasharray: '4,3', curve: 'step-after' }),
      Plot.lineY(data.filter((p) => p.peer_median !== null && p.peer_median !== undefined),
        { x: 'date', y: 'peer_median', stroke: 'var(--peer)', strokeOpacity: 0.7, strokeDasharray: '1,3', curve: 'step-after' }),
      Plot.lineY(data, { x: 'date', y: 'value', stroke: 'var(--actual)', strokeWidth: 2, curve: 'step-after' }),
      Plot.dot(outliers, { x: 'date', y: 'value', r: 4, fill: 'var(--alert)', stroke: 'white', title: (p: SeriesPoint) =>
        `${p.bucket}\nactual ${p.value}\nexpected ${p.expected} (${p.lower?.toFixed(0)}-${p.upper?.toFixed(0)})` }),
      Plot.dot(data.filter((p) => p.excluded), { x: 'date', y: 'value', r: 5, stroke: 'var(--muted)', fill: 'none',
        title: () => 'Excluded from the baseline by a triage decision' }),
      Plot.ruleY([0], { stroke: 'var(--grid)' }),
      Plot.tip(data, Plot.pointerX({ x: 'date', y: 'value', title: (p: SeriesPoint) =>
        `${p.bucket.replace('T', ' ')}\nactual ${p.value ?? '-'}\nexpected ${p.expected ?? '-'}` +
        (p.lower !== null ? `\nnormal ${p.lower?.toFixed(0)}-${p.upper?.toFixed(0)}` : '') +
        (p.peer_median !== null && p.peer_median !== undefined ? `\npeer median ${p.peer_median}` : '') })),
    ];
    if (highlight) marks.push(Plot.ruleX([toDate(highlight)], { stroke: 'var(--alert)', strokeOpacity: 0.4 }));
    return Plot.plot({ width, height, marginLeft: 56, x: { type: 'time', label: null }, y: { grid: true, label },
      style: { background: 'transparent', color: 'var(--text)' }, marks });
  }, [points, highlight, label, height]);
  return (
    <div>
      <div ref={ref} className="chart" role="img" aria-label={`${label} against its learned normal`} />
      <div className="legend">
        <span><i className="swatch actual" /> actual</span>
        <span><i className="swatch band" /> learned normal</span>
        <span><i className="swatch expected" /> expected</span>
        <span><i className="swatch peer" /> peer median</span>
        <span><i className="swatch alert" /> outside normal</span>
      </div>
    </div>
  );
}

/** Result of a pivot: a multi-series timeline, a bar chart, or nothing (the table shows it). */
/** What a chart of these rows shows, in words, when the usual picture would be misleading or empty. */
export function chartNote(columns: string[], rows: Row[]): string | null {
  if (!rows.length || !columns.includes('bucket')) return null;
  const keys = columns.filter((c) => c !== 'bucket' && c !== 'value');
  const points = new Map<string, Set<string>>();
  for (const r of rows) {
    const k = keys.map((c) => r[c]).join(' / ') || 'value';
    points.set(k, (points.get(k) ?? new Set()).add(String(r.bucket)));
  }
  const most = Math.max(...[...points.values()].map((s) => s.size));
  if (most > 1) return null;
  const only = String(rows[0].bucket).replace('T', ' ').slice(0, 16);
  return `Everything here happened in one time slot (${only}), so there is no trend to draw. Shown as bars instead.`;
}

export function StepChart({ columns, rows, view }: { columns: string[]; rows: Row[]; view: string }) {
  const keys = columns.filter((c) => c !== 'bucket' && c !== 'value');
  const note = chartNote(columns, rows);
  const scalar = rows.length === 1 && !columns.includes('bucket') && keys.length === 0;
  const ref = usePlot((width) => {
    if (!rows.length || scalar) return null;
    if (columns.includes('bucket') && !note) {
      const data = rows.map((r) => ({ ...r, date: toDate(r.bucket), series: keys.map((k) => r[k]).join(' / ') || 'value' }));
      // Dots as well as lines: a series with only a few points is still visible.
      return Plot.plot({ width, height: 240, marginLeft: 56, color: { legend: keys.length > 0, type: 'categorical' },
        x: { type: 'time', label: null }, y: { grid: true, label: 'value' },
        style: { background: 'transparent', color: 'var(--text)' },
        marks: [Plot.lineY(data, { x: 'date', y: 'value', stroke: 'series', curve: 'step-after' }),
          Plot.dot(data, { x: 'date', y: 'value', stroke: 'series', r: 3 }),
          Plot.ruleY([0], { stroke: 'var(--grid)' }),
          Plot.tip(data, Plot.pointerX({ x: 'date', y: 'value', stroke: 'series' }))] });
    }
    if (columns.includes('bucket')) {
      // One time slot: a bar per series reads better than a line of single points.
      const data = rows.map((r) => ({ label: keys.map((k) => r[k] ?? '∅').join(' / ') || 'value', value: Number(r.value) }));
      return Plot.plot({ width, height: Math.max(120, data.length * 26 + 40), marginLeft: Math.min(260, width / 3),
        x: { grid: true, label: 'value' }, y: { label: null }, style: { background: 'transparent', color: 'var(--text)' },
        marks: [Plot.barX(data, { y: 'label', x: 'value', fill: 'var(--actual)', sort: { y: '-x' } }),
          Plot.text(data, { y: 'label', x: 'value', text: (d: { value: number }) => d.value.toLocaleString('en-GB'), dx: 4, textAnchor: 'start' })] });
    }
    if (view === 'table' || !keys.length) return null;
    const data = rows.slice(0, 25).map((r) => ({ label: keys.map((k) => r[k] ?? '∅').join(' / '), value: Number(r.value) }));
    return Plot.plot({ width, height: Math.max(120, data.length * 22 + 40), marginLeft: Math.min(260, width / 3),
      x: { grid: true, label: 'value' }, y: { label: null },
      style: { background: 'transparent', color: 'var(--text)' },
      marks: [Plot.barX(data, { y: 'label', x: 'value', fill: 'var(--actual)', sort: { y: '-x' } }),
        Plot.text(data, { y: 'label', x: 'value', text: (d: { value: number }) => d.value.toLocaleString('en-GB'), dx: 4, textAnchor: 'start' })] });
  }, [columns, rows, view]);
  if (scalar) return <p className="bignumber"><strong>{Number(rows[0].value).toLocaleString('en-GB')}</strong></p>;
  return (
    <div>
      {note && <p className="muted small chart-note" role="note">{note}</p>}
      <div ref={ref} className="chart" />
    </div>
  );
}
