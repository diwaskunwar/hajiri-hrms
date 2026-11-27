import { del, download, downloadPost, get, post, put } from './client';

/** Finance: journals for accounting, bank salary files, statutory deposits and deadlines (/api/v1/finance). */
export const finance = {
  accounts: () => get('/finance/accounts'),
  createAccount: (b) => post('/finance/accounts', b),
  updateAccount: (id, b) => put(`/finance/accounts/${id}`, b),
  mapping: () => get('/finance/mapping'),
  saveMapping: (items) => put('/finance/mapping', { items }),

  journals: (q) => get('/finance/journals', q),
  generate: () => post('/finance/journals/generate'),
  voidJournal: (id, reason) => post(`/finance/journals/${id}/void`, { reason }),
  exportJournals: (format, ids) =>
    downloadPost('/finance/journals/export', ids?.length ? { format, ids } : { format }, format === 'tally' ? 'tally.xml' : 'journals.csv'),

  bankFormats: () => get('/finance/bank-formats'),
  createBankFormat: (b) => post('/finance/bank-formats', b),
  updateBankFormat: (id, b) => put(`/finance/bank-formats/${id}`, b),
  payRuns: () => get('/finance/pay-runs'),
  bankFiles: (runId) => get('/finance/bank-files', runId ? { runId } : {}),
  makeBankFile: (runId, formatId) => post('/finance/bank-files', { runId, formatId }),
  approveBankFile: (id) => post(`/finance/bank-files/${id}/approve`),
  voidBankFile: (id) => post(`/finance/bank-files/${id}/void`),
  downloadBankFile: (id, name) => download(`/finance/bank-files/${id}/download`, name),

  statutory: (fy) => get('/finance/statutory', fy ? { fy } : {}),
  recordDeposit: (b) => post('/finance/statutory/deposits', b),
  deleteDeposit: (id) => del(`/finance/statutory/deposits/${id}`),
  etds: (bsYear, bsMonth) => download(`/finance/statutory/etds.csv?bsYear=${bsYear}&bsMonth=${bsMonth}`, `etds-${bsYear}-${bsMonth}.csv`),
  calendar: () => get('/finance/calendar'),
};

export const money = (v) => `Rs ${Number(v || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

export const DEPOSIT_STATUS = {
  nothing: { label: '—', color: 'gray' },
  due: { label: 'Due', color: 'blue' },
  partial: { label: 'Part paid', color: 'yellow' },
  overdue: { label: 'Overdue', color: 'red' },
  deposited: { label: 'Deposited', color: 'green' },
};
