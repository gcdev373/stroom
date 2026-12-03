// How the graph names and colours things. Colour is the kind of thing; each kind is named for its role because
// "host" is ambiguous (a person's machine, a server that ran an application, a machine reached over the network).
export const COLOUR: Record<string, string> = {
  user: '#2f6fb0', machine: '#6a8d3a', department: '#8a5fb5', system: '#c0742b', server: '#7a8590', feed: '#b5485f',
  site: '#4a9a9a', group: '#9aa4ae',
};

export const KIND_NAME: Record<string, string> = {
  user: 'User', machine: 'Machine', department: 'Department', system: 'Application', server: 'Server', feed: 'Feed',
  site: 'Site', group: 'Group',
};

export const REL_NAME: Record<string, string> = {
  uses: 'uses', uses_machine: 'works on', member_of: 'member of', runs_on: 'runs on', arrives_via: 'arrives via',
  connects_to: 'connects to', logs_on_as: 'logs on as', located_at: 'located at',
};

/** The relationship kinds the filter offers, in the order an analyst thinks of them. */
export const REL_FILTERS: { key: string; label: string }[] = [
  { key: 'uses', label: 'People use applications' },
  { key: 'uses_machine', label: 'People work on machines' },
  { key: 'logs_on_as', label: 'Logons from machines' },
  { key: 'connects_to', label: 'Machines connect to machines' },
  { key: 'member_of', label: 'Department membership' },
  { key: 'runs_on', label: 'Applications run on servers' },
  { key: 'arrives_via', label: 'Applications arrive via feeds' },
];
