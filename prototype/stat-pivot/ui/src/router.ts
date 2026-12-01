// Hash-based routing: every view is a URL, so the browser's back/forward buttons replay the analytical trail and
// any view can be shared. Routes:
//   #/                               overview: a card per category of concern
//   #/category/<key>                 incidents in one category, ordered by concern
//   #/incident/<incidentId>          an incident (instant page; the assessment arrives afterwards)
//   #/incident/<id>/step/<i>         the same, focused on trail step i
//   #/findings                       the raw findings list
//   #/finding/<findingId>            triage a single finding
//   #/health                         source health
//   #/rules                          known behaviours
import { useEffect, useState } from 'react';

export type Route =
  | { name: 'overview' }
  | { name: 'category'; category: string }
  | { name: 'incident'; incidentId: string; step: number | null }
  | { name: 'findings' }
  | { name: 'finding'; findingId: string; step: number | null }
  | { name: 'health' }
  | { name: 'rules' };

export function parse(hash: string): Route {
  const parts = hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent);
  const step = parts[2] === 'step' && parts[3] !== undefined ? Number(parts[3]) : null;
  const validStep = step !== null && Number.isFinite(step) ? step : null;
  if (parts[0] === 'category' && parts[1]) return { name: 'category', category: parts[1] };
  if (parts[0] === 'incident' && parts[1]) return { name: 'incident', incidentId: parts[1], step: validStep };
  if (parts[0] === 'finding' && parts[1]) return { name: 'finding', findingId: parts[1], step: validStep };
  if (parts[0] === 'findings') return { name: 'findings' };
  if (parts[0] === 'health') return { name: 'health' };
  if (parts[0] === 'rules') return { name: 'rules' };
  return { name: 'overview' };
}

const withStep = (base: string, step: number | null) => (step === null ? base : `${base}/step/${step}`);

export function href(route: Route): string {
  switch (route.name) {
    case 'category':
      return `#/category/${encodeURIComponent(route.category)}`;
    case 'incident':
      return withStep(`#/incident/${encodeURIComponent(route.incidentId)}`, route.step);
    case 'finding':
      return withStep(`#/finding/${encodeURIComponent(route.findingId)}`, route.step);
    case 'findings':
      return '#/findings';
    case 'health':
      return '#/health';
    case 'rules':
      return '#/rules';
    default:
      return '#/';
  }
}

export function go(route: Route): void {
  window.location.hash = href(route);
}

export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(() => parse(window.location.hash));
  useEffect(() => {
    const onChange = () => setRoute(parse(window.location.hash));
    window.addEventListener('hashchange', onChange);
    return () => window.removeEventListener('hashchange', onChange);
  }, []);
  return route;
}
