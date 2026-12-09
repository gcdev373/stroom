import { StrictMode, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { api, currentUser, signIn } from './api';
import { FindingPage, IncidentPage } from './IncidentPage';
import { CategoryList, Overview } from './Overview';
import { useRoute } from './router';
import type { Ontology } from './types';
import { Closed } from './Closed';
import { GraphPage } from './GraphPage';
import { NewSystemPage, NewSystems } from './NewSystems';
import { FindingsList, Rules, SourceHealth } from './Views';
import { RulePage } from './RulePage';
import { EntityList } from './Entities';
import { EntityPage } from './EntityPage';
import { SelectionPage, selectionOf } from './SelectionPage';
import './styles.css';

function SignIn({ onDone }: { onDone: () => void }) {
  const [name, setName] = useState('');
  return (
    <form className="panel sign-in" onSubmit={(e) => { e.preventDefault(); if (/^[A-Za-z0-9._@-]{1,64}$/.test(name)) { signIn(name); onDone(); } }}>
      <h1>Stat-pivot prototype</h1>
      <p className="muted">Prototype identity only: your name is recorded against decisions and rules.
        Real sign-in will come from Stroom's identity provider.</p>
      <label>Your name<input autoFocus value={name} onChange={(e) => setName(e.target.value)} pattern="[A-Za-z0-9._@\-]{1,64}" /></label>
      <button type="submit" disabled={!name}>Continue</button>
    </form>
  );
}

function App() {
  const route = useRoute();
  const [user, setUser] = useState(currentUser());
  const [ontology, setOntology] = useState<Ontology | null>(null);
  const [engine, setEngine] = useState<string>('');
  useEffect(() => {
    api.ontology().then(setOntology).catch(() => undefined);
    api.health().then((h) => setEngine(h.llm.mode === 'live' ? `AI: ${h.llm.model ?? 'model'}` : 'AI: mock (no LLM configured)'))
      .catch(() => setEngine('backend unavailable'));
  }, []);
  if (!user) return <SignIn onDone={() => setUser(currentUser())} />;
  return (
    <>
      <nav className="top">
        <a href="#/" className={['overview', 'category', 'incident'].includes(route.name) ? 'active' : ''}>Overview</a>
        <a href="#/findings" className={route.name === 'findings' || route.name === 'finding' ? 'active' : ''}>All findings</a>
        <a href="#/health" className={route.name === 'health' ? 'active' : ''}>Source health</a>
        <a href="#/entities" className={route.name === 'entities' || route.name === 'entity' ? 'active' : ''}>Entities</a>
        <a href="#/graph" className={route.name === 'graph' ? 'active' : ''}>Graph</a>
        <a href="#/closed" className={route.name === 'closed' ? 'active' : ''}>Closed</a>
        <a href="#/new-systems" className={route.name === 'new-systems' || route.name === 'new-system' ? 'active' : ''}>New systems</a>
        <a href="#/rules" className={route.name === 'rules' || route.name === 'rule' ? 'active' : ''}>Known behaviours</a>
        <span className="spacer" />
        <span className="muted small">{engine}</span>
        <span className="muted small">signed in as {user}</span>
      </nav>
      <div className="page">
        {route.name === 'overview' && <Overview />}
        {route.name === 'category' && <CategoryList category={route.category} />}
        {route.name === 'incident' && (
          <IncidentPage incidentId={route.incidentId} step={route.step} focus={route.focus} ontology={ontology} />
        )}
        {route.name === 'findings' && <FindingsList />}
        {route.name === 'finding' && <FindingPage findingId={route.findingId} step={route.step} ontology={ontology} />}
        {route.name === 'health' && <SourceHealth />}
        {route.name === 'graph' && <GraphPage centre={route.centre} incident={route.incident} />}
        {route.name === 'closed' && <Closed />}
        {route.name === 'new-systems' && <NewSystems />}
        {route.name === 'new-system' && <NewSystemPage system={route.system} />}
        {route.name === 'rules' && <Rules />}
        {route.name === 'rule' && <RulePage ruleId={route.ruleId} />}
        {route.name === 'entities' && <EntityList kind={route.kind} />}
        {route.name === 'entity' && <EntityPage node={route.node} />}
        {route.name === 'together' && <SelectionPage ids={selectionOf(route.node)} back={`#/entity/${encodeURIComponent(route.node)}`} />}
      </div>
    </>
  );
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>);
