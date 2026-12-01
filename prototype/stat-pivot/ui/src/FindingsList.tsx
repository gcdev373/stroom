// The ranked findings list, with a re-trawl button and a toggle to show suppressed findings.
import { useEffect, useState } from 'react';
import { api } from './api';
import { findingSummary, findingTitle, num } from './format';
import type { Finding } from './types';

export function FindingsList() {
  const [findings, setFindings] = useState<Finding[] | null>(null);
  const [showSuppressed, setShowSuppressed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = () => api.findings(showSuppressed).then(setFindings).catch((e) => setError((e as Error).message));
  useEffect(() => { load(); }, [showSuppressed]); // eslint-disable-line react-hooks/exhaustive-deps

  const retrawl = async () => {
    setBusy(true);
    setError(null);
    try {
      const report = await api.retrawl();
      setMessage(`Re-trawled in ${String(report.seconds)}s with the current rules: ${String(report.findings)} findings.`);
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section>
      <header className="list-head">
        <h1>Findings</h1>
        <label><input type="checkbox" checked={showSuppressed} onChange={(e) => setShowSuppressed(e.target.checked)} />
          show suppressed</label>
        <button className="secondary" onClick={retrawl} disabled={busy}>{busy ? 'Trawling…' : 'Re-trawl now'}</button>
      </header>
      {message && <p className="notice" role="status">{message}</p>}
      {error && <p className="error-text" role="alert">{error}</p>}
      {!findings && !error && <p className="muted">Loading…</p>}
      <ol className="findings">
        {findings?.map((f) => (
          <li key={f.finding_id} className={`finding ${f.status}`}>
            <a href={`#/finding/${encodeURIComponent(f.finding_id)}`}>
              <span className="rank">{f.rank}</span>
              <span className={`kind ${f.kind}`}>{f.kind.replace('_', ' ')}</span>
              <span className="title">{findingTitle(f)}<span className="muted"> ({f.entity_dim})</span></span>
              <span className="summary">{findingSummary(f)}</span>
              <span className="badges">
                {f.source_health === 'degraded' && <span className="badge degraded" title={f.degraded_feeds ?? ''}>source degraded</span>}
                {f.source_health === 'source' && <span className="badge source">data source</span>}
                {f.status === 'suppressed' && <span className="badge suppressed" title={f.suppressed_by ?? ''}>suppressed</span>}
                {f.status === 'rule_exceeded' && <span className="badge exceeded">rule exceeded</span>}
              </span>
              <span className="score">{num(f.score, 1)}</span>
            </a>
          </li>
        ))}
      </ol>
    </section>
  );
}
