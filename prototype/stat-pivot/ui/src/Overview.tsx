// Landing page: a card per category of concern, each showing its top incidents as plain-language headlines, plus
// a banner for feeds we cannot currently see. Concern is a shared 1-5 scale, so a quiet category is not pushed
// down by a noisy one.
import { useEffect, useState } from 'react';
import { api } from './api';
import { when } from './format';
import type { CategoryCard, Incident, Overview as OverviewData } from './types';

export function ConcernBadge({ level }: { level: number }) {
  return <span className={`concern c${level}`} title={`Concern ${level} of 5`}>{'●'.repeat(level)}{'○'.repeat(5 - level)}</span>;
}

export function Overview() {
  const [data, setData] = useState<OverviewData | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.overview().then(setData).catch((e) => setError((e as Error).message)); }, []);
  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;
  return (
    <section>
      <h1>What needs attention</h1>
      {data.source_health.length > 0 && (
        <div className="banner" role="status">
          <strong>Data we cannot fully see:</strong>{' '}
          {data.source_health.map((h, i) => (
            <span key={i} className={`badge ${h.status}`}>{h.feed} {h.status} {when(h.start)}–{when(h.end)}</span>
          ))}
          <a href="#/health"> details</a>
        </div>
      )}
      <div className="category-grid">
        {data.categories.map((card) => <CategoryCardView key={card.category} card={card} />)}
      </div>
      {data.new_systems.length > 0 && (
        <article className="panel new-systems-card">
          <h2><a href="#/new-systems">New systems</a></h2>
          <p className="muted small">First seen recently and held out of the statistics until you declare them live.</p>
          <ul>
            {data.new_systems.map((s) => (
              <li key={s.system}><a href="#/new-systems"><strong>{s.system}</strong></a>{' '}
                <span className="muted small">since {when(s.first_seen)} · {s.events.toLocaleString()} events · {s.actions.join(', ')}</span></li>
            ))}
          </ul>
        </article>
      )}
    </section>
  );
}

function CategoryCardView({ card }: { card: CategoryCard }) {
  return (
    <article className={`panel category ${card.high > 0 ? 'hot' : ''}`}>
      <header>
        <h2><a href={`#/category/${card.category}`}>{card.title}</a></h2>
        <p className="muted small">{card.description}</p>
        <p className="counts">
          <span><strong>{card.open}</strong> open</span>
          <span className={card.high ? 'high' : ''}><strong>{card.high}</strong> high concern</span>
          {card.degraded > 0 && <span className="badge degraded">{card.degraded} partly unseen</span>}
        </p>
      </header>
      {card.top.length === 0 && <p className="muted">Nothing open.</p>}
      <ol className="top-incidents">
        {card.top.map((i) => (
          <li key={i.incident_id}>
            <a href={`#/incident/${i.incident_id}`}>
              <ConcernBadge level={i.concern_level} />
              <span className="headline-text">{i.headline}</span>
              {i.finding_count > 1 && <span className="muted small"> {i.finding_count} findings</span>}
              {i.source_degraded && <span className="badge degraded">partly unseen</span>}
            </a>
          </li>
        ))}
      </ol>
      {card.open > card.top.length && <a className="more" href={`#/category/${card.category}`}>All {card.open} →</a>}
    </article>
  );
}

export function CategoryList({ category }: { category: string }) {
  const [items, setItems] = useState<Incident[] | null>(null);
  const [title, setTitle] = useState(category);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setItems(null);
    api.incidents(category).then(setItems).catch((e) => setError((e as Error).message));
    api.overview().then((o) => setTitle(o.categories.find((c) => c.category === category)?.title ?? category)).catch(() => undefined);
  }, [category]);
  return (
    <section>
      <a href="#/" className="link">← Overview</a>
      <h1>{title}</h1>
      {error && <p className="error-text" role="alert">{error}</p>}
      {!items && !error && <p className="muted">Loading…</p>}
      <ol className="incidents">
        {items?.map((i) => (
          <li key={i.incident_id}>
            <a href={`#/incident/${i.incident_id}`}>
              <ConcernBadge level={i.concern_level} />
              <span className="incident-main">
                <span className="headline-text">{i.headline}</span>
                <span className="muted small">{i.facts[0]}</span>
              </span>
              <span className="incident-meta">
                {i.finding_count} finding{i.finding_count === 1 ? '' : 's'} · {when(i.start)}
                {i.secondary_categories.map((c) => <span key={c} className="badge">{c.replace('_', ' ')}</span>)}
                {i.source_degraded && <span className="badge degraded">partly unseen</span>}
              </span>
            </a>
          </li>
        ))}
      </ol>
      {items && items.length === 0 && <p className="muted">Nothing open in this category.</p>}
    </section>
  );
}
