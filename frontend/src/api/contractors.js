import { del, get, patch, post } from './client';

/** Contractor payments (/api/v1/contractors) and the shared contractor directory and cost centres (/api/v1/workforce). */
export const contractorsApi = {
  summary: () => get('/contractors/summary'),
  tdsCategories: () => get('/contractors/tds-categories'),
  payments: (q) => get('/contractors/payments', q),
  payment: (id) => get(`/contractors/payments/${id}`),
  create: (b) => post('/contractors/payments', b),
  update: (id, b) => patch(`/contractors/payments/${id}`, b),
  submit: (id) => post(`/contractors/payments/${id}/submit`),
  decide: (id, decision, reason) => post(`/contractors/payments/${id}/decide`, reason ? { decision, reason } : { decision }),
  cancel: (id, reason) => post(`/contractors/payments/${id}/cancel`, reason ? { reason } : {}),
  pay: (id, b) => post(`/contractors/payments/${id}/pay`, b),

  directory: () => get('/workforce/contractors'),
  createContractor: (b) => post('/workforce/contractors', b),
  updateContractor: (id, b) => patch(`/workforce/contractors/${id}`, b),

  costCentres: () => get('/workforce/cost-centres'),
  createCostCentre: (b) => post('/workforce/cost-centres', b),
  updateCostCentre: (id, b) => patch(`/workforce/cost-centres/${id}`, b),
  deleteCostCentre: (id) => del(`/workforce/cost-centres/${id}`),
};

export const PAYMENT_STATUS = {
  draft: { label: 'Draft', color: 'gray' },
  pending: { label: 'Waiting for approval', color: 'orange' },
  approved: { label: 'Approved, to pay', color: 'blue' },
  rejected: { label: 'Rejected', color: 'red' },
  cancelled: { label: 'Cancelled', color: 'gray' },
  paid: { label: 'Paid', color: 'green' },
};
