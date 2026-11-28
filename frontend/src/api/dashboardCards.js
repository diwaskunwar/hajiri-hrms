import { del, download, get, post, put } from './client';

/** My dashboard cards, the activity log and scheduled reports. */
export const insightsApi = {
  cards: () => get('/dashboard/cards'),
  saveCards: (cards) => put('/dashboard/cards', { cards }),
  resetCards: () => del('/dashboard/cards'),
  activity: (q) => get('/dashboard/activity', q),
  schedules: () => get('/reports/schedules'),
  sentToMe: () => get('/reports/schedules/mine'),
  createSchedule: (b) => post('/reports/schedules', b),
  updateSchedule: (id, b) => put(`/reports/schedules/${id}`, b),
  deleteSchedule: (id) => del(`/reports/schedules/${id}`),
  runSchedule: (id) => post(`/reports/schedules/${id}/run`),
  scheduleFile: (id, name) => download(`/reports/schedules/${id}/file`, name),
};
