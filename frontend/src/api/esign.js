import { del, get, post, put } from './client';

/** E-signatures: HR sends PDFs to employees, who sign them in the app (/api/v1/esign). */
export const esign = {
  summary: () => get('/esign/summary'),
  list: (q) => get('/esign/requests', q),
  get: (id) => get(`/esign/requests/${id}`),
  create: (b) => post('/esign/requests', b),
  update: (id, b) => put(`/esign/requests/${id}`, b),
  send: (id) => post(`/esign/requests/${id}/send`),
  sendAgain: (id) => post(`/esign/requests/${id}/send-again`),
  remind: (id) => post(`/esign/requests/${id}/remind`),
  void: (id, reason) => post(`/esign/requests/${id}/void`, { reason }),
  events: (id) => get(`/esign/requests/${id}/events`),
  verify: (id) => get(`/esign/requests/${id}/verify`),
  uploadPages: (fileId) => get(`/esign/uploads/${fileId}/pages`),

  bulk: (b) => post('/esign/bulk', b),
  fromLetter: (b) => post('/esign/from-letter', b),
  batch: (batchId) => get('/esign/requests', { batch: batchId }),
  remindBatch: (batchId) => post(`/esign/batches/${batchId}/remind`),
  sendBatch: (batchId) => post(`/esign/batches/${batchId}/send`),
  voidBatch: (batchId, reason) => post(`/esign/batches/${batchId}/void`, { reason }),

  mine: () => get('/esign/mine'),
  mySignature: () => get('/esign/my-signature'),
  saveMySignature: (signature) => put('/esign/my-signature', { signature }),
  deleteMySignature: () => del('/esign/my-signature'),
  viewed: (id) => post(`/esign/requests/${id}/viewed`),
  sign: (id, b) => post(`/esign/requests/${id}/sign`, b),
  decline: (id, reason) => post(`/esign/requests/${id}/decline`, { reason }),
  /** A file for an attachment field, sent on its own before signing: {fileId, name, bytes}. */
  addAttachment: (id, b) => post(`/esign/requests/${id}/attachments`, b),
  attachmentUrl: (id, signerId, index) => `/api/v1/esign/requests/${id}/attachments/${signerId}/${index}`,
  savedFields: () => get('/esign/saved-fields'),
  saveFields: (fields) => put('/esign/saved-fields', { fields }),

  originalUrl: (id, download = false) => `/api/v1/esign/requests/${id}/original${download ? '?download=1' : ''}`,
  signedUrl: (id, download = false) => `/api/v1/esign/requests/${id}/signed${download ? '?download=1' : ''}`,
  /** An upload not attached yet (the draft's PDF before the request exists). */
  uploadUrl: (fileId) => `/api/v1/files/${fileId}`,
};

export const STATUS = {
  draft: { label: 'Draft', color: 'gray' },
  sent: { label: 'Out for signing', color: 'blue' },
  completed: { label: 'Completed', color: 'green' },
  declined: { label: 'Declined', color: 'red' },
  voided: { label: 'Voided', color: 'gray' },
};

export const SIGNER_STATUS = {
  pending: { label: 'Waiting', color: 'yellow' },
  signed: { label: 'Signed', color: 'green' },
  declined: { label: 'Declined', color: 'red' },
};

/** Box colours per signer, in order. */
export const SIGNER_COLORS = ['#2563eb', '#db2777', '#d97706', '#059669', '#7c3aed', '#0891b2', '#dc2626', '#4d7c0f'];
