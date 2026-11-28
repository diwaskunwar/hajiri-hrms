import { del, get, post, put } from './client';

/** Job architecture: grades and pay bands, families, job descriptions, merit cycles (/api/v1/jobs). */
export const jobs = {
  catalogue: () => get('/jobs/catalogue'),
  createFamily: (b) => post('/jobs/families', b),
  updateFamily: (id, b) => put(`/jobs/families/${id}`, b),
  deleteFamily: (id) => del(`/jobs/families/${id}`),
  createGrade: (b) => post('/jobs/grades', b),
  updateGrade: (id, b) => put(`/jobs/grades/${id}`, b),
  deleteGrade: (id) => del(`/jobs/grades/${id}`),
  place: (designationId, b) => put(`/jobs/designations/${designationId}`, b),
  payBands: () => get('/jobs/pay-bands'),

  jds: () => get('/jobs/descriptions'),
  jd: (id) => get(`/jobs/descriptions/${id}`),
  createJd: (b) => post('/jobs/descriptions', b),
  updateJd: (id, b) => put(`/jobs/descriptions/${id}`, b),
  deleteJd: (id) => del(`/jobs/descriptions/${id}`),
  jdAction: (id, action) => post(`/jobs/descriptions/${id}/${action}`),
  myJd: () => get('/jobs/my-description'),
  acknowledgeJd: (id, b) => post(`/jobs/my-description/${id}/acknowledge`, b),

  cycles: () => get('/jobs/merit-cycles'),
  cycle: (id) => get(`/jobs/merit-cycles/${id}`),
  createCycle: (b) => post('/jobs/merit-cycles', b),
  updateCycle: (id, b) => put(`/jobs/merit-cycles/${id}`, b),
  cycleAction: (id, action, b) => post(`/jobs/merit-cycles/${id}/${action}`, b),
  setProposal: (id, pid, b) => put(`/jobs/merit-cycles/${id}/proposals/${pid}`, b),
};

export const money = (v) =>
  v == null || v === '' ? '—' : `Rs ${Number(v).toLocaleString('en-IN', { minimumFractionDigits: 0, maximumFractionDigits: 2 })}`;

export const JD_STATUS = {
  draft: { label: 'Draft', color: 'gray' },
  published: { label: 'In force', color: 'green' },
  retired: { label: 'Retired', color: 'dark' },
};

export const CYCLE_STATUS = {
  draft: { label: 'Draft', color: 'gray' },
  submitted: { label: 'Waiting for approval', color: 'yellow' },
  approved: { label: 'Approved', color: 'blue' },
  applied: { label: 'Applied', color: 'green' },
  cancelled: { label: 'Cancelled', color: 'dark' },
};
