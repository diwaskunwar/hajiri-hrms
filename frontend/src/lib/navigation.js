/**
 * The sidebar: sections of entries, each entry optionally with the sub-pages (the tabs of its hub in pages/hubs.jsx).
 * One place for the menu and the ⌘K palette. Filters on any entry or sub-page:
 *   roles        shown to these roles (admin always)
 *   employeeOnly shown to accounts linked to an employee
 *   features     shown while any of these modules is on (Settings → Features)
 *   needs        group access (lib/group: hub, view, admin, companies, transfer)
 *   badge        a live count ('approvals', 'signatures')
 * navigation.test.js checks every path against the app's routes.
 */
import {
  IconAddressBook,
  IconBriefcase,
  IconBuildingBank,
  IconBeach,
  IconBuildingSkyscraper,
  IconCalendarEvent,
  IconCalendarStats,
  IconCash,
  IconChartHistogram,
  IconClockHour4,
  IconConfetti,
  IconFileCertificate,
  IconHome,
  IconHourglass,
  IconLayoutDashboard,
  IconLayoutKanban,
  IconLifebuoy,
  IconListCheck,
  IconReceipt2,
  IconReceiptRefund,
  IconReportAnalytics,
  IconScale,
  IconSettings,
  IconSignature,
  IconTargetArrow,
  IconUserPlus,
  IconUsers,
} from '@tabler/icons-react';
import { AREA, STAFF_ROLES } from './access';

const ATT = ['manager', ...AREA.attendance];

export const NAV_SECTIONS = [
  {
    id: 'me',
    title: 'My work',
    items: [
      { to: '/', label: 'Home', icon: IconHome, employeeOnly: true, keywords: ['today', 'clock in', 'clock out', 'punch'] },
      { to: '/dashboard', label: 'My dashboard', icon: IconLayoutDashboard, keywords: ['cards', 'summary', 'numbers', 'overview', 'kpi'] },
      {
        to: '/approvals',
        label: 'Approvals',
        icon: IconListCheck,
        roles: STAFF_ROLES,
        badge: 'approvals',
        keywords: ['approve', 'requests', 'inbox'],
      },
      {
        to: '/me/attendance',
        label: 'My attendance',
        icon: IconCalendarStats,
        employeeOnly: true,
        keywords: ['field visit', 'roster', 'shift swap'],
        children: [
          { to: '/me/attendance', label: 'Attendance' },
          { to: '/me/attendance/roster', label: 'My shifts' },
          { to: '/me/attendance/visits', label: 'Field visits', features: ['field'] },
          { to: '/me/attendance/devices', label: 'My phones' },
        ],
      },
      { to: '/me/leave', label: 'Time off', icon: IconBeach, employeeOnly: true, keywords: ['leave', 'holiday', 'vacation', 'apply'] },
      {
        to: '/me/timesheet',
        label: 'Timesheet',
        icon: IconHourglass,
        employeeOnly: true,
        features: ['time'],
        keywords: ['timer', 'project', 'hours', 'log time'],
      },
      {
        to: '/me/payslips',
        label: 'Pay & tax',
        icon: IconReceipt2,
        employeeOnly: true,
        keywords: ['salary', 'pay', 'tax', 'payslip'],
        children: [
          { to: '/me/payslips', label: 'Payslips' },
          { to: '/me/payslips/tax', label: 'Tax savings' },
        ],
      },
      {
        to: '/me/claims',
        label: 'Claims & travel',
        icon: IconReceiptRefund,
        employeeOnly: true,
        features: ['expenses'],
        keywords: ['expense', 'reimbursement', 'travel', 'tada', 'advance'],
        children: [
          { to: '/me/claims', label: 'Expense claims' },
          { to: '/me/claims/travel', label: 'Travel' },
        ],
      },
      {
        to: '/me/profile/documents',
        label: 'My documents',
        icon: IconFileCertificate,
        employeeOnly: true,
        features: ['documents'],
        badge: 'signatures',
        keywords: ['letters', 'certificate', 'policy', 'sign', 'signature', 'contract', 'acknowledge'],
        children: [
          { to: '/me/profile/documents', label: 'Documents & letters' },
          { to: '/me/profile/sign', label: 'Sign documents', badge: 'signatures' },
          { to: '/me/profile/signature', label: 'My signature' },
          { to: '/me/profile/job', label: 'My job' },
        ],
      },
      {
        to: '/me/growth',
        label: 'Growth',
        icon: IconTargetArrow,
        employeeOnly: true,
        features: ['performance', 'learning'],
        keywords: ['goals', 'kpi', 'review', 'appraisal', 'training', 'learning', '1-on-1'],
        children: [
          { to: '/me/growth', label: 'Goals', features: ['performance'] },
          { to: '/me/growth/reviews', label: 'Reviews', features: ['performance'] },
          { to: '/me/growth/one-on-ones', label: 'Check-ins', features: ['performance'] },
          { to: '/me/growth/feedback', label: 'Feedback', features: ['performance'] },
          { to: '/me/growth/learning', label: 'Learning', features: ['learning'] },
        ],
      },
      { to: '/tasks', label: 'Tasks', icon: IconLayoutKanban, features: ['tasks'], keywords: ['to-do', 'todo', 'board', 'kanban'] },
      {
        to: '/me/help',
        label: 'Help',
        icon: IconLifebuoy,
        employeeOnly: true,
        features: ['helpdesk'],
        keywords: ['ticket', 'question', 'hr help', 'resign', 'grievance', 'complaint'],
        children: [
          { to: '/me/help', label: 'Questions' },
          { to: '/me/help/grievances', label: 'Complaints' },
        ],
      },
    ],
  },
  {
    id: 'company',
    title: 'Company',
    items: [
      {
        to: '/people',
        label: 'People',
        icon: IconAddressBook,
        keywords: ['directory', 'org chart', 'colleagues'],
        children: [
          { to: '/people', label: 'Directory' },
          { to: '/people/org-chart', label: 'Org chart' },
        ],
      },
      {
        to: '/engage',
        label: 'News',
        icon: IconConfetti,
        keywords: ['kudos', 'announcements', 'birthdays', 'surveys', 'polls'],
        children: [
          { to: '/engage', label: 'Feed' },
          { to: '/engage/surveys', label: 'Surveys & polls', features: ['surveys'] },
          { to: '/engage/suggestions', label: 'Suggestions', roles: ['hr'], features: ['suggestions'] },
        ],
      },
    ],
  },
  {
    id: 'hr',
    title: 'People & HR',
    items: [
      {
        to: '/employees',
        label: 'Employees',
        icon: IconUsers,
        roles: ['hr'],
        keywords: ['staff', 'add employee', 'onboarding', 'exit'],
        match: ['/employees/', '/hr/employees/'],
        children: [
          { to: '/employees', label: 'All employees' },
          { to: '/employees/structure', label: 'Departments' },
          { to: '/employees/onboarding', label: 'Onboarding', features: ['lifecycle'] },
          { to: '/employees/exits', label: 'Exits', features: ['lifecycle'] },
          { to: '/employees/requests', label: 'Profile changes' },
        ],
      },
      {
        to: '/employees/documents',
        label: 'Documents & signing',
        icon: IconSignature,
        roles: ['hr'],
        features: ['documents'],
        keywords: ['documents', 'letters', 'templates', 'policies', 'verify', 'e-sign', 'signature', 'contract', 'bulk'],
        children: [
          { to: '/employees/documents', label: 'Documents & letters' },
          { to: '/employees/signatures', label: 'E-signatures' },
        ],
      },
      {
        to: '/relations',
        label: 'Conduct',
        icon: IconScale,
        roles: ['hr'],
        keywords: ['grievance', 'disciplinary', 'warning', 'milestones', 'retirement', 'acting', 'deputation', 'kye'],
        children: [
          { to: '/relations', label: 'Complaints' },
          { to: '/relations/disciplinary', label: 'Warnings' },
          { to: '/relations/milestones', label: 'Milestones' },
          { to: '/relations/assignments', label: 'Temporary roles' },
          { to: '/relations/kye', label: 'Staff checks' },
          { to: '/relations/devices', label: 'Approved phones' },
        ],
      },
      { to: '/helpdesk', label: 'Help desk', icon: IconLifebuoy, roles: ['hr'], features: ['helpdesk'], keywords: ['tickets', 'queries'] },
    ],
  },
  {
    id: 'time',
    title: 'Time & attendance',
    items: [
      {
        to: '/attendance',
        label: 'Attendance',
        icon: IconClockHour4,
        roles: ATT,
        keywords: ["who's in", 'today', 'exceptions', 'overtime', 'fix punch', 'roster'],
        children: [
          { to: '/attendance', label: 'Today' },
          { to: '/attendance/from-home', label: 'Work from home' },
          { to: '/attendance/exceptions', label: 'Needs checking', roles: AREA.attendance },
          { to: '/attendance/overtime', label: 'Overtime', roles: AREA.attendance },
          { to: '/attendance/timesheets', label: 'Timesheets', features: ['time'] },
          { to: '/attendance/rosters', label: 'Rosters' },
          { to: '/attendance/visits', label: 'Field visits', features: ['field'] },
          { to: '/attendance/projects', label: 'Projects', roles: AREA.attendance, features: ['time'] },
          { to: '/attendance/issues', label: 'Issues' },
          { to: '/attendance/penalties', label: 'Late penalties', roles: AREA.attendance },
          { to: '/attendance/upload', label: 'Import', roles: AREA.attendance },
          { to: '/attendance/fix', label: 'Fix clock-in' },
        ],
      },
      {
        to: '/leave',
        label: 'Leave',
        icon: IconCalendarEvent,
        roles: ATT,
        keywords: ['calendar', 'balances', 'policies', 'time off'],
        children: [
          { to: '/leave', label: 'Calendar' },
          { to: '/leave/balances', label: 'Balances', roles: AREA.attendance },
          { to: '/leave/policies', label: 'Leave rules', roles: AREA.attendance },
          { to: '/leave/history', label: 'Past requests', roles: AREA.attendance },
        ],
      },
    ],
  },
  {
    id: 'pay',
    title: 'Pay & expenses',
    items: [
      {
        to: '/payroll',
        label: 'Payroll',
        icon: IconCash,
        roles: AREA.payroll,
        keywords: ['pay run', 'salary', 'tax', 'loans', 'ssf'],
        children: [
          { to: '/payroll', label: 'Run payroll' },
          { to: '/payroll/structures', label: 'Salary templates' },
          { to: '/payroll/assignments', label: 'Salaries' },
          { to: '/payroll/declarations', label: 'Tax savings proof' },
          { to: '/payroll/loans', label: 'Loans & advances' },
          { to: '/payroll/held-pay', label: 'Paused pay' },
          { to: '/payroll/optimum-cit', label: 'Best CIT amount' },
          { to: '/payroll/opening-balances', label: 'Starting balances' },
          { to: '/payroll/reports', label: 'Pay reports' },
          { to: '/payroll/rules', label: 'Tax & SSF rules' },
        ],
      },
      {
        to: '/finance',
        label: 'Finance & accounting',
        icon: IconBuildingBank,
        roles: AREA.payroll,
        keywords: [
          'tally',
          'journal',
          'voucher',
          'bank file',
          'tds',
          'ssf deposit',
          'etds',
          'accounts',
          'ledger',
          'cost centre',
          'contractor',
        ],
        children: [
          { to: '/finance', label: 'Tax deposits' },
          { to: '/finance/journals', label: 'Tally export' },
          { to: '/finance/bank-files', label: 'Bank files' },
          { to: '/finance/contractors', label: 'Contractor payments', features: ['contractors'] },
          { to: '/finance/accounts', label: 'Chart of accounts' },
          { to: '/finance/cost-centres', label: 'Cost centres' },
        ],
      },
      {
        to: '/expenses',
        label: 'Expenses & travel',
        icon: IconReceiptRefund,
        roles: ['manager', 'hr'],
        features: ['expenses'],
        keywords: ['claims', 'reimbursement', 'travel', 'tada'],
        children: [
          { to: '/expenses', label: 'Claims' },
          { to: '/expenses/travel', label: 'Travel' },
          { to: '/expenses/policies', label: 'Expense rules', roles: ['hr'] },
        ],
      },
    ],
  },
  {
    id: 'talent',
    title: 'Talent',
    items: [
      {
        to: '/hiring',
        label: 'Hiring',
        icon: IconUserPlus,
        roles: ['manager', ...AREA.hiring],
        features: ['hiring'],
        keywords: ['jobs', 'vacancy', 'candidates', 'interview', 'offer', 'recruitment'],
        children: [
          { to: '/hiring', label: 'Jobs' },
          { to: '/hiring/pipeline', label: 'Candidates' },
          { to: '/hiring/interviews', label: 'Interviews' },
          { to: '/hiring/requisitions', label: 'Job requests' },
          { to: '/hiring/analytics', label: 'Hiring numbers', roles: AREA.hiring },
        ],
      },
      {
        to: '/jobs',
        label: 'Jobs & pay',
        icon: IconBriefcase,
        roles: AREA.payroll,
        keywords: ['grade', 'pay band', 'salary band', 'job description', 'jd', 'increment', 'merit', 'raise', 'compa', 'job family', 'position', 'vacancy', 'vacant', 'headcount', 'manpower', 'seat', 'budget'],
        children: [
          { to: '/jobs', label: 'Pay grades' },
          { to: '/jobs/designations', label: 'Job titles' },
          { to: '/jobs/positions', label: 'Positions' },
          { to: '/jobs/headcount', label: 'Headcount plan' },
          { to: '/jobs/descriptions', label: 'Job descriptions' },
          { to: '/jobs/merit', label: 'Pay raises' },
          { to: '/jobs/pay-bands', label: 'Pay vs grade' },
        ],
      },
      {
        to: '/performance',
        label: 'Performance',
        icon: IconTargetArrow,
        roles: ['manager', 'hr'],
        features: ['performance', 'learning'],
        keywords: ['goals', 'kpi', 'appraisal', 'review cycle', 'training', 'learning'],
        children: [
          { to: '/performance', label: 'Goals', features: ['performance'] },
          { to: '/performance/reviews', label: 'Reviews', features: ['performance'] },
          { to: '/performance/nine-box', label: 'Talent grid', features: ['performance'], roles: ['hr'] },
          { to: '/performance/learning', label: 'Learning', features: ['learning'] },
        ],
      },
    ],
  },
  {
    id: 'insights',
    title: 'Insights',
    items: [
      { to: '/overview', label: 'Overview', icon: IconLayoutDashboard, roles: ['hr', 'executive'], keywords: ['dashboard'] },
      {
        to: '/insights',
        label: 'Analytics',
        icon: IconChartHistogram,
        roles: AREA.insights,
        keywords: ['insights', 'headcount', 'attrition', 'people cost', 'trends'],
      },
      {
        to: '/reports',
        label: 'Reports',
        icon: IconReportAnalytics,
        roles: ['hr'],
        keywords: ['export', 'csv', 'register', 'report builder', 'birthdays', 'nominees', 'schedule', 'audit', 'history', 'activity'],
        children: [
          { to: '/reports', label: 'All reports' },
          { to: '/reports/builder', label: 'Build a report' },
          { to: '/reports/scheduled', label: 'Auto-send' },
          { to: '/reports/activity', label: 'Who changed what' },
        ],
      },
    ],
  },
  {
    id: 'group',
    title: 'Group',
    items: [
      {
        to: '/group',
        label: 'Group',
        icon: IconBuildingSkyscraper,
        needs: 'hub',
        keywords: ['companies', 'sister company', 'consolidated', 'group dashboard', 'all companies'],
        children: [
          { to: '/group', label: 'Overview', needs: 'view' },
          { to: '/group/people', label: 'People', needs: 'view' },
          { to: '/group/reports', label: 'Group reports', needs: 'view' },
          { to: '/group/companies', label: 'Companies', needs: 'companies' },
          { to: '/group/access', label: 'Access', needs: 'admin' },
          { to: '/group/transfers', label: 'Transfers', needs: 'transfer' },
          { to: '/group/policies', label: 'Group rules', needs: 'admin' },
        ],
      },
    ],
  },
  {
    id: 'admin',
    title: 'Administration',
    items: [
      {
        to: '/settings',
        label: 'Settings',
        icon: IconSettings,
        roles: ['hr'],
        keywords: ['shifts', 'holidays', 'devices', 'users', 'rules', 'setup', 'features'],
        children: [
          { to: '/settings', label: 'Company & rules' },
          { to: '/settings/shifts', label: 'Shifts' },
          { to: '/settings/work-week', label: 'Work week' },
          { to: '/settings/holidays', label: 'Holidays' },
          { to: '/settings/devices', label: 'Devices' },
          { to: '/settings/locations', label: 'Locations' },
          { to: '/settings/users', label: 'Users & roles' },
          { to: '/settings/approvals', label: 'Who approves' },
          { to: '/settings/features', label: 'Modules' },
          { to: '/settings/language', label: 'Language & wording' },
          { to: '/settings/setup', label: 'Getting started' },
        ],
      },
    ],
  },
];

/** Every path the sidebar can show, entries and sub-pages. */
export function allPaths(sections = NAV_SECTIONS) {
  return sections.flatMap((s) => s.items.flatMap((i) => [i.to, ...(i.children ?? []).map((c) => c.to)]));
}

/**
 * The sidebar link for the current page: the link that is the page itself, else the longest link that is a parent of
 * it (so /employees/documents picks "Documents & letters", not "Employees"; /payroll/runs/7 picks "Pay runs"), else
 * an entry whose `match` prefix fits (an employee's detail page belongs to Employees). Returns {to, item} or null.
 */
export function activeLink(pathname, items) {
  const links = items.flatMap((i) => [{ to: i.to, item: i }, ...(i.children ?? []).map((c) => ({ to: c.to, item: i }))]);
  const exact = links.find((l) => l.to === pathname);
  if (exact) return exact;
  let best = null;
  for (const l of links) {
    if (l.to !== '/' && pathname.startsWith(`${l.to}/`) && (!best || l.to.length > best.to.length)) best = l;
  }
  if (best) return best;
  const owner = items.find((i) => (i.match ?? []).some((m) => pathname.startsWith(m)));
  return owner ? { to: owner.to, item: owner } : null;
}
