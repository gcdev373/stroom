// Hash-based routing: every view is a URL, so the browser's back/forward buttons replay the analytical trail and
// any view can be shared. Routes:
//   #/                               findings list
//   #/finding/<findingId>            triage a finding (opens a session)
//   #/finding/<findingId>/step/<i>   the same, focused on trail step i
//   #/health                         source health
//   #/rules                          known behaviours
import { useEffect, useState } from 'react';

export type Route =
  | { name: 'findings' }
  | { name: 'finding'; findingId: string; step: number | null }
  | { name: 'health' }
  | { name: 'rules' };

export function parse(hash: string): Route {
  const parts = hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent);
  if (parts[0] === 'finding' && parts[1]) {
    const step = parts[2] === 'step' && parts[3] !== undefined ? Number(parts[3]) : null;
    return { name: 'finding', findingId: parts[1], step: Number.isFinite(step) ? step : null };
  }
  if (parts[0] === 'health') return { name: 'health' };
  if (parts[0] === 'rules') return { name: 'rules' };
  return { name: 'findings' };
}

export function href(route: Route): string {
  switch (route.name) {
    case 'finding':
      return `#/finding/${encodeURIComponent(route.findingId)}${route.step === null ? '' : `/step/${route.step}`}`;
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
