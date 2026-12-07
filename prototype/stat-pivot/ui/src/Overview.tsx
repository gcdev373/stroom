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
  // Two rows of three tiles: the three categories with the most to look at (five incidents each), then the second
  // tier: operational change, new systems and data we cannot fully see (three each).
  const top = data.categories.filter((c) => c.tier === 1);
  const second = data.categories.filter((c) => c.tier !== 1);
  return (
    <section>
      <h1>What needs attention</h1>
      <div className="category-grid">
        {top.map((card) => <CategoryCardView key={card.category} card={card} />)}
        {second.map((card) => <CategoryCardView key={card.category} card={card} />)}
        <NewSystemsTile systems={data.new_systems} />
        <DataGapsTile gaps={data.data_gaps} />
      </div>
    </section>
  );
}

const SHOWN_SECOND_ROW = 3;

/** New systems, drawn like the other tiles: each is its own page. */
function NewSystemsTile({ systems }: { systems: OverviewData['new_systems'] }) {
  return (
    <article className="panel category">
      <header>
        <h2>New systems</h2>
        <p className="muted small">Applications first seen recently, held out of the statistics until you declare them live.</p>
        <p className="counts"><span><strong>{systems.length}</strong> to review</span></p>
      </header>
      {systems.length === 0 && <p className="muted">Nothing new.</p>}
      <ol className="top-incidents">
        {systems.slice(0, SHOWN_SECOND_ROW).map((s) => (
          <li key={s.system}>
            <a href={`#/new-systems/${encodeURIComponent(s.system)}`}>
              <span className="headline-text">{s.system}</span>
              <span className="muted small">since {when(s.first_seen)} · {s.events.toLocaleString()} events · {s.actions.join(', ')}</span>
            </a>
          </li>
        ))}
      </ol>
      {systems.length > SHOWN_SECOND_ROW && <a className="more" href="#/new-systems">All {systems.length} →</a>}
    </article>
  );
}

/** Data we cannot fully see: each unhealthy feed period investigated on its own incident page. */
function DataGapsTile({ gaps }: { gaps: OverviewData['data_gaps'] }) {
  return (
    <article className={`panel category ${gaps.count > 0 ? 'hot' : ''}`}>
      <header>
        <h2>Data we cannot fully see</h2>
        <p className="muted small">Feeds that went silent, ran low or arrived late: findings that depend on them are marked.</p>
        <p className="counts"><span><strong>{gaps.count}</strong> recent gap{gaps.count === 1 ? '' : 's'}</span>
          <span><strong>{gaps.feeds}</strong> feed{gaps.feeds === 1 ? '' : 's'}</span></p>
      </header>
      {gaps.periods.length === 0 && <p className="muted">Every feed is healthy.</p>}
      <ol className="top-incidents">
        {gaps.periods.map((g) => (
          <li key={`${g.feed}-${g.start}`}>
            <a href={g.incident_id ? `#/incident/${g.incident_id}` : '#/health'}>
              <span className={`badge ${g.status}`}>{g.status}</span>
              <span className="headline-text">{g.feed}</span>
              <span className="muted small">{when(g.start)} – {when(g.end).split(', ').pop()} · {g.hours} h</span>
            </a>
          </li>
        ))}
      </ol>
      {gaps.count > gaps.periods.length && <a className="more" href="#/health">All {gaps.count} →</a>}
    </article>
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
