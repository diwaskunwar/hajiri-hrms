import { get, put } from './client';

/** Talent views: the 9-box and hiring analytics (/api/v1/talent). */
export const talent = {
  nineBox: (cycle) => get('/talent/nine-box', cycle ? { cycle } : {}),
  setPotential: (reviewId, potential) => put(`/talent/reviews/${reviewId}/potential`, { potential }),
  hiringAnalytics: (q) => get('/talent/hiring-analytics', q),
};
