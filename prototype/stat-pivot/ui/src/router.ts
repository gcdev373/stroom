// Hash-based routing: every view is a URL, so the browser's back/forward buttons replay the analytical trail and
// any view can be shared. Routes:
//   #/                               overview: a card per category of concern
//   #/category/<key>                 incidents in one category, ordered by concern
//   #/incident/<incidentId>          an incident (instant page; the assessment arrives afterwards)
//   #/incident/<id>/step/<i>         the same, focused on trail step i
//   #/incident/<id>/finding/<fid>    the same page, charting one finding of the incident (optionally /step/<i>)
//   #/findings                       the raw findings list
//   #/finding/<findingId>            a finding: resolves to its incident's page, focused on it
//   #/graph                          the estate, as departments, applications, feeds and servers
//   #/graph/incident/<id>            the neighbourhood of everything an incident is about
//   #/graph/<kind>:<name>            the neighbourhood of one entity
//   #/closed                         incidents closed by a decision, with what was recorded
//   #/new-systems/<system>           one new system: its profile and the declare-live form
//   #/new-systems                    systems first seen recently, to review and declare live
//   #/health                         source health
//   #/rules                          known behaviours
//   #/rules/<ruleId>                 one known behaviour: what it tolerates, why, and who recorded it
//   #/entities[/<kind>]              every entity, ordered by how many open findings relate to it
//   #/entity/<kind>:<name>           one entity: what is open about it, then what was closed before
//   #/together/<kind>:<name>         the findings ticked on that entity page, dealt with in one decision
//                                    (the ids are kept in session storage under the same key, so a reload keeps them)
import { useEffect, useState } from 'react';

export type Route =
  | { name: 'overview' }
  | { name: 'category'; category: string }
  | { name: 'incident'; incidentId: string; step: number | null; focus: string | null }
  | { name: 'findings' }
  | { name: 'finding'; findingId: string; step: number | null }
  | { name: 'health' }
  | { name: 'graph'; centre: string | null; incident: string | null }
  | { name: 'closed' }
  | { name: 'new-systems' }
  | { name: 'new-system'; system: string }
  | { name: 'rules' }
  | { name: 'rule'; ruleId: string }
  | { name: 'entities'; kind: string | null }
  | { name: 'entity'; node: string }
  | { name: 'together'; node: string };

export function parse(hash: string): Route {
  const parts = hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent);
  const step = parts[2] === 'step' && parts[3] !== undefined ? Number(parts[3]) : null;
  const validStep = step !== null && Number.isFinite(step) ? step : null;
  if (parts[0] === 'category' && parts[1]) return { name: 'category', category: parts[1] };
  if (parts[0] === 'incident' && parts[1]) {
    // #/incident/<id>[/finding/<fid>][/step/<i>]
    let at = 2;
    let focus: string | null = null;
    if (parts[at] === 'finding' && parts[at + 1]) {
      focus = parts[at + 1];
      at += 2;
    }
    const n = parts[at] === 'step' && parts[at + 1] !== undefined ? Number(parts[at + 1]) : null;
    return { name: 'incident', incidentId: parts[1], step: n !== null && Number.isFinite(n) ? n : null, focus };
  }
  if (parts[0] === 'finding' && parts[1]) return { name: 'finding', findingId: parts[1], step: validStep };
  if (parts[0] === 'findings') return { name: 'findings' };
  if (parts[0] === 'health') return { name: 'health' };
  if (parts[0] === 'graph') {
    if (parts[1] === 'incident' && parts[2]) return { name: 'graph', centre: null, incident: parts[2] };
    return { name: 'graph', centre: parts[1] ?? null, incident: null };
  }
  if (parts[0] === 'closed') return { name: 'closed' };
  if (parts[0] === 'new-systems') return parts[1] ? { name: 'new-system', system: parts[1] } : { name: 'new-systems' };
  if (parts[0] === 'entities') return { name: 'entities', kind: parts[1] ?? null };
  if (parts[0] === 'entity' && parts[1]) return { name: 'entity', node: parts[1] };
  if (parts[0] === 'together' && parts[1]) return { name: 'together', node: parts[1] };
  if (parts[0] === 'rules') return parts[1] ? { name: 'rule', ruleId: parts[1] } : { name: 'rules' };
  return { name: 'overview' };
}

const withStep = (base: string, step: number | null) => (step === null ? base : `${base}/step/${step}`);

export function href(route: Route): string {
  switch (route.name) {
    case 'category':
      return `#/category/${encodeURIComponent(route.category)}`;
    case 'incident': {
      const base = `#/incident/${encodeURIComponent(route.incidentId)}`;
      return withStep(route.focus ? `${base}/finding/${encodeURIComponent(route.focus)}` : base, route.step);
    }
    case 'finding':
      return withStep(`#/finding/${encodeURIComponent(route.findingId)}`, route.step);
    case 'findings':
      return '#/findings';
    case 'health':
      return '#/health';
    case 'graph':
      if (route.incident) return `#/graph/incident/${encodeURIComponent(route.incident)}`;
      return route.centre ? `#/graph/${encodeURIComponent(route.centre)}` : '#/graph';
    case 'closed':
      return '#/closed';
    case 'new-systems':
      return '#/new-systems';
    case 'new-system':
      return `#/new-systems/${encodeURIComponent(route.system)}`;
    case 'rules':
      return '#/rules';
    case 'rule':
      return `#/rules/${encodeURIComponent(route.ruleId)}`;
    case 'entities':
      return route.kind ? `#/entities/${encodeURIComponent(route.kind)}` : '#/entities';
    case 'together':
      return `#/together/${encodeURIComponent(route.node)}`;
    case 'entity':
      return `#/entity/${encodeURIComponent(route.node)}`;
    default:
      return '#/';
  }
}

export function go(route: Route): void {
  window.location.hash = href(route);
}

/** Navigate without adding a history entry, so Back does not return to a URL that only redirects. */
export function replace(route: Route): void {
  window.location.replace(href(route));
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
