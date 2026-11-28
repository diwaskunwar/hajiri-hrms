import { del, get, post, put } from './client';

/** The candidate's pre-boarding portal (no sign-in; the token in the link is the key). */
export const preboarding = {
  portal: (token) => get(`/public/preboarding/${token}`),
  respond: (token, b) => post(`/public/preboarding/${token}/respond`, b),
  saveDetails: (token, b) => put(`/public/preboarding/${token}/details`, b),
  upload: (token, b) => post(`/public/preboarding/${token}/files`, b),
  removeFile: (token, id) => del(`/public/preboarding/${token}/files/${id}`),
};
