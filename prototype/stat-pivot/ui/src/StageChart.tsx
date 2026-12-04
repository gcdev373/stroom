// One stacked bar chart per kill-chain stage: everything on one time axis, what is new or suspect in red and the
// ordinary in greys and blues, with a key. A single sentence above it says what to see.
import * as Plot from '@observablehq/plot';
import { useEffect, useRef } from 'react';
import type { StageChart as StageChartData } from './types';

const ORDINARY = ['#5b7fa6', '#8aa6c4', '#a9bcd0', '#7d8c99', '#b4bfc9', '#6f93b0', '#93a3b3', '#c3ccd5'];
const RED = ['#c0392b', '#e0574a', '#a93226', '#ef8a80', '#d35400'];

export function StageChart({ chart }: { chart: StageChartData }) {
  const ref = useRef<HTMLDivElement>(null);
  const flagged = new Set(chart.flag);
  const colours = new Map<string, string>();
  let o = 0, r = 0;
  for (const name of chart.series) colours.set(name, flagged.has(name) ? RED[r++ % RED.length] : ORDINARY[o++ % ORDINARY.length]);

  useEffect(() => {
    const host = ref.current;
    if (!host) return;
    const days = chart.grain === 'day';
    const every = Math.max(1, Math.ceil(chart.buckets.length / 8));       // at most about eight labels on the axis
    const label = (b: string, i: number) => {
      if (i % every !== 0) return '';
      const d = new Date(b);
      const date = d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short' });
      return days ? date : `${String(d.getHours()).padStart(2, '0')}:00${d.getHours() < every ? ` ${date}` : ''}`;
    };
    const node = Plot.plot({
      width: host.clientWidth || 640, height: 230, marginLeft: 44, marginBottom: 28,
      style: { background: 'transparent', color: 'var(--text)' },
      // The domain is the incident's whole window, identical for every stage, so the charts line up.
      x: { type: 'band', domain: chart.buckets, label: null, tickFormat: label, padding: 0.1 },
      y: { grid: true, label: 'events' },
      color: { domain: chart.series, range: chart.series.map((s) => colours.get(s) as string) },
      marks: [
        Plot.barY(chart.rows, { x: 'bucket', y: 'value', fill: 'series', order: chart.series, title: (d: { series: string; value: number; bucket: string }) =>
          `${d.series}\n${d.value.toLocaleString('en-GB')} at ${d.bucket.replace('T', ' ').slice(0, 16)}` }),
        Plot.ruleY([0]),
      ],
    });
    host.replaceChildren(node);
    return () => host.replaceChildren();
  }, [chart]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <figure className="stage-chart">
      <figcaption><strong>{chart.title}</strong></figcaption>
      <p className="takeaway">{chart.takeaway}</p>
      <div ref={ref} className="chart" role="img" aria-label={chart.title} />
      <p className="key small">
        {chart.series.map((s) => (
          <span key={s}><i style={{ background: colours.get(s) }} />{s}{flagged.has(s) ? ' \u25CF' : ''}</span>
        ))}
      </p>
      {chart.flag.length > 0 && <p className="muted small"><span className="red-dot">●</span> in red: {chart.flag_label}</p>}
      <p className="muted small">{chart.description}</p>
    </figure>
  );
}

