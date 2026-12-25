// k6 load test for the BICMA CMS. READ-ONLY: it only loads the public pages and public GET endpoints.
// It never submits a complaint, logs in, or calls any write endpoint, so it is safe on the live site.
//   k6 run -e BASE_URL=https://test-bicma.systems.gov.bt backend/k6/load.js
//   (VUS and DURATION can be changed: -e VUS=20 -e DURATION=2m)
import http from 'k6/http';
import { check, sleep, group } from 'k6';

const BASE = (__ENV.BASE_URL || 'https://test-bicma.systems.gov.bt').replace(/\/$/, '');

export const options = {
  stages: [
    { duration: '20s', target: Number(__ENV.VUS || 5) },        // ramp up
    { duration: __ENV.DURATION || '1m', target: Number(__ENV.VUS || 5) },  // hold
    { duration: '10s', target: 0 },                              // ramp down
  ],
  thresholds: {
    http_req_failed: ['rate<0.02'],        // under 2% errors
    http_req_duration: ['p(95)<1500'],     // 95% of requests under 1.5 s
  },
};

// The API throttles repeated requests from one address, so a 429 is "working as designed", not a failure.
http.setResponseCallback(http.expectedStatuses({ min: 200, max: 399 }, 429));

export default function () {
  group('page shell', () => {
    const r = http.get(`${BASE}/`);
    check(r, { 'home 200': (x) => x.status === 200, 'has security headers': (x) => !!x.headers['X-Content-Type-Options'] });
    http.get(`${BASE}/track`);
  });
  group('public API', () => {
    check(http.get(`${BASE}/api/public/stats/`), { 'stats ok': (x) => x.status === 200 || x.status === 429 });
    check(http.get(`${BASE}/api/public/captcha/`), { 'captcha ok': (x) => x.status === 200 || x.status === 429 });
  });
  sleep(1 + Math.random() * 2);
}
