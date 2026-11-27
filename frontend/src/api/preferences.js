import { del, get, post, put } from './client';

/** My own preferences (appearance, menu) and the company's work week. */
export const preferencesApi = {
  all: () => get('/me/preferences'),
  save: (key, value) => put(`/me/preferences/${key}`, value),
  reset: (key) => del(`/me/preferences/${key}`),
};

export const workWeekApi = {
  overview: () => get('/workforce/work-week'),
  apply: (body) => post('/workforce/work-week/apply', body),
  saveDefaults: (value) => put('/settings/workforce.defaults', value),
};
