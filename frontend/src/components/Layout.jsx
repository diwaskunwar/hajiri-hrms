import {
  ActionIcon,
  AppShell,
  Avatar,
  Badge,
  Box,
  Burger,
  Group,
  Indicator,
  Menu,
  NavLink,
  ScrollArea,
  Stack,
  Text,
  Tooltip,
  UnstyledButton,
  useMantineColorScheme,
} from '@mantine/core';
import { useDisclosure, useHotkeys, useMediaQuery } from '@mantine/hooks';
import { Spotlight, spotlight } from '@mantine/spotlight';
import {
  IconAdjustmentsHorizontal,
  IconBell,
  IconBuildingBank,
  IconCalendarEvent,
  IconCalendarStats,
  IconChecklist,
  IconClockEdit,
  IconClockHour4,
  IconCoin,
  IconFileInvoice,
  IconFingerprint,
  IconGavel,
  IconHome,
  IconLayoutDashboard,
  IconLayoutSidebar,
  IconLogout,
  IconPalette,
  IconMoon,
  IconReceipt2,
  IconReportAnalytics,
  IconSearch,
  IconSelector,
  IconSun,
  IconUserCircle,
  IconUserShield,
  IconUsers,
  IconAlertTriangle,
  IconListCheck,
  IconBeach,
  IconCash,
  IconFileCertificate,
  IconAdjustments,
  IconSettings,
  IconScale,
  IconLayoutKanban,
  IconHourglass,
  IconReceiptRefund,
  IconTargetArrow,
  IconLifebuoy,
  IconAddressBook,
  IconConfetti,
  IconUserPlus,
  IconChartHistogram,
  IconBriefcase,
  IconBuildingSkyscraper,
  IconBuildingCommunity,
  IconArrowsExchange,
  IconCopy,
  IconKey,
} from '@tabler/icons-react';
import { Suspense, useEffect, useMemo, useState } from 'react';
import { LanguageSwitch } from './LanguageSwitch';
import { NavCustomizer } from './NavCustomizer';
import { PageSkeleton } from './Skeletons';
import { warmCommonPages } from '../lib/prefetch';
import { usePreferences } from '../lib/preferences';
import { IconChevronDown } from '@tabler/icons-react';
import { Link, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { NotificationsBell } from './NotificationsBell';
import { useAuth } from '../auth/AuthProvider';
import { useCompanies } from '../auth/CompaniesProvider';
import { CompanySwitcher } from './CompanySwitcher';
import { notifications as notifApi, workflow as workflowApi } from '../api';
import { Brand } from './Brand';
import { PopupNotices } from './relations/PopupNotices';
import { OfflineBanner } from './OfflineBanner';
import { AREA } from '../lib/access';
import { activeLink, NAV_SECTIONS } from '../lib/navigation';
import { esign as esignApi } from '../api/esign';
import { useFeatures } from '../lib/features';

const COLLAPSED_KEY = 'hj-nav-collapsed';

function readCollapsed() {
  try {
    return new Set(JSON.parse(localStorage.getItem(COLLAPSED_KEY) || '[]'));
  } catch {
    return new Set();
  }
}

function saveCollapsed(set) {
  try {
    localStorage.setItem(COLLAPSED_KEY, JSON.stringify([...set]));
  } catch {
    /* private window or blocked storage: the sidebar just forgets */
  }
}

/** Extra jump targets for the command palette: tabs inside pages. */
const JUMPS = [
  {
    to: '/group',
    label: 'Group overview',
    group: 'Group',
    needs: 'view',
    icon: IconBuildingSkyscraper,
    keywords: ['consolidated', 'all companies', 'dashboard'],
  },
  {
    to: '/group/people',
    label: 'Group people directory',
    group: 'Group',
    needs: 'view',
    icon: IconAddressBook,
    keywords: ['headcount', 'all companies'],
  },
  {
    to: '/group/reports',
    label: 'Group reports',
    group: 'Group',
    needs: 'view',
    icon: IconReportAnalytics,
    keywords: ['consolidated', 'csv'],
  },
  {
    to: '/group/companies',
    label: 'Group companies',
    group: 'Group',
    needs: 'companies',
    icon: IconBuildingCommunity,
    keywords: ['add company', 'sister company'],
  },
  {
    to: '/group/access',
    label: 'Group access and roles',
    group: 'Group',
    needs: 'admin',
    icon: IconKey,
    keywords: ['membership', 'invite', 'group roles'],
  },
  {
    to: '/group/transfers',
    label: 'Transfer to a sister company',
    group: 'Group',
    needs: 'transfer',
    icon: IconArrowsExchange,
    keywords: ['move employee'],
  },
  {
    to: '/group/policies',
    label: 'Group rules',
    group: 'Group',
    needs: 'admin',
    icon: IconCopy,
    keywords: ['templates', 'leave types'],
  },
  { to: '/reports/builder', label: 'Build a report', group: 'Reports', roles: ['hr'], icon: IconReportAnalytics },
  { to: '/settings/features', label: 'Features (switch modules on or off)', group: 'Settings', roles: ['hr'], icon: IconSettings },
  { to: '/relations/disciplinary', label: 'Disciplinary cases', group: 'Conduct', roles: ['hr'], icon: IconScale },
  {
    to: '/relations/milestones',
    label: 'Milestones (retirements, contract ends)',
    group: 'Conduct',
    roles: ['hr'],
    icon: IconCalendarEvent,
  },
  { to: '/relations/kye', label: 'Staff checks', group: 'Conduct', roles: ['hr'], icon: IconChecklist },
  { to: '/me/help/grievances', label: 'Raise a grievance', group: 'Help desk', icon: IconLifebuoy },
  { to: '/attendance/exceptions', label: 'Attendance exceptions', group: 'Attendance', roles: AREA.attendance, icon: IconAlertTriangle },
  { to: '/attendance/overtime', label: 'Overtime review', group: 'Attendance', roles: AREA.attendance, icon: IconClockHour4 },
  {
    to: '/attendance/from-home',
    label: 'Work from home check-ins',
    group: 'Attendance',
    roles: ['manager', ...AREA.attendance],
    icon: IconHome,
  },
  { to: '/attendance/fix', label: 'Fix clock-in', group: 'Attendance', roles: ['manager', ...AREA.attendance], icon: IconClockEdit },
  { to: '/leave/history', label: 'Past requests', group: 'Leave', roles: AREA.attendance, icon: IconListCheck },
  { to: '/leave/balances', label: 'Leave balances', group: 'Leave', roles: AREA.attendance, icon: IconAdjustments },
  { to: '/leave/policies', label: 'Leave rules', group: 'Leave', roles: AREA.attendance, icon: IconAdjustmentsHorizontal },
  { to: '/payroll/structures', label: 'Salary templates', group: 'Payroll', roles: AREA.payroll, icon: IconCoin },
  { to: '/payroll/assignments', label: 'Salaries', group: 'Payroll', roles: AREA.payroll, icon: IconFileInvoice },
  { to: '/payroll/declarations', label: 'Tax savings proof', group: 'Payroll', roles: AREA.payroll, icon: IconFileCertificate },
  { to: '/payroll/loans', label: 'Loans & advances', group: 'Payroll', roles: AREA.payroll, icon: IconBuildingBank },
  { to: '/payroll/reports', label: 'Pay reports', group: 'Payroll', roles: AREA.payroll, icon: IconReportAnalytics },
  { to: '/payroll/optimum-cit', label: 'Best CIT amount', group: 'Payroll', roles: AREA.payroll, icon: IconCoin },
  { to: '/payroll/held-pay', label: 'Paused pay', group: 'Payroll', roles: AREA.payroll, icon: IconCash },
  { to: '/payroll/opening-balances', label: 'Starting balances', group: 'Payroll', roles: AREA.payroll, icon: IconFileInvoice },
  { to: '/payroll/rules', label: 'Tax & SSF rules', group: 'Payroll', roles: AREA.payroll, icon: IconGavel },
  { to: '/employees/structure', label: 'Departments', group: 'Employees', roles: ['hr'], icon: IconBriefcase },
  { to: '/employees/onboarding', label: 'Onboarding', group: 'Employees', roles: ['hr'], icon: IconUserPlus, features: ['lifecycle'] },
  { to: '/employees/exits', label: 'Exits', group: 'Employees', roles: ['hr'], icon: IconLogout, features: ['lifecycle'] },
  {
    to: '/employees/documents',
    label: 'Documents & letters',
    group: 'Employees',
    roles: ['hr'],
    icon: IconFileCertificate,
    features: ['documents'],
  },
  { to: '/employees/requests', label: 'Profile change requests', group: 'Employees', roles: ['hr'], icon: IconListCheck },
  { to: '/people/org-chart', label: 'Org chart', group: 'People', icon: IconAddressBook },
  {
    to: '/attendance/timesheets',
    label: 'Timesheets',
    group: 'Attendance',
    roles: ['manager', ...AREA.attendance],
    icon: IconHourglass,
    features: ['time'],
  },
  {
    to: '/attendance/rosters',
    label: 'Rosters & shift swaps',
    group: 'Attendance',
    roles: ['manager', ...AREA.attendance],
    icon: IconCalendarEvent,
  },
  {
    to: '/attendance/visits',
    label: 'Field visits',
    group: 'Attendance',
    roles: ['manager', ...AREA.attendance],
    icon: IconClockHour4,
    features: ['field'],
  },
  {
    to: '/attendance/issues',
    label: 'Attendance issues and reminders',
    group: 'Attendance',
    roles: ['manager', ...AREA.attendance],
    icon: IconAlertTriangle,
  },
  {
    to: '/attendance/penalties',
    label: 'Late penalties and attendance rules',
    group: 'Attendance',
    roles: AREA.attendance,
    icon: IconClockHour4,
  },
  { to: '/attendance/upload', label: 'Upload attendance (CSV)', group: 'Attendance', roles: AREA.attendance, icon: IconClockEdit },
  { to: '/settings/shifts', label: 'Shifts', group: 'Settings', roles: ['hr'], icon: IconClockHour4 },
  { to: '/settings/holidays', label: 'Holidays', group: 'Settings', roles: ['hr'], icon: IconCalendarEvent },
  { to: '/settings/devices', label: 'Devices', group: 'Settings', roles: ['hr'], icon: IconFingerprint },
  { to: '/settings/users', label: 'Users & roles', group: 'Settings', roles: ['hr'], icon: IconUserShield },
  { to: '/settings/approvals', label: 'Who approves', group: 'Settings', roles: ['hr'], icon: IconListCheck },
  { to: '/settings/setup', label: 'Getting started', group: 'Settings', roles: ['hr'], icon: IconChecklist },
];

const ACCOUNT = [
  { to: '/me/notifications', label: 'Notifications', icon: IconBell },
  { to: '/me/profile', label: 'Profile & privacy', icon: IconUserCircle },
  { to: '/me/profile/documents', label: 'My documents', icon: IconFileCertificate, features: ['documents'] },
  { to: '/me/profile/security', label: 'Password & 2-step', icon: IconUserShield },
];

function isActive(path, to) {
  if (to === '/') return path === '/';
  return path === to || path.startsWith(`${to}/`);
}

export function Layout() {
  const [opened, { toggle, close }] = useDisclosure();
  const mobile = useMediaQuery('(max-width: 48em)', false);
  const { user, logout, hasRole } = useAuth();
  const { access: groupAccess, active: activeCompany, me: myCompanies, switchTo } = useCompanies();
  const { colorScheme } = useMantineColorScheme();
  const { nav: navPrefs, setAppearance } = usePreferences();
  const [customising, setCustomising] = useState(false);
  const loc = useLocation();
  const nav = useNavigate();
  const [unread, setUnread] = useState(0);
  const [pendingApprovals, setPendingApprovals] = useState(0);
  const [toSign, setToSign] = useState(0);
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const [openItems, setOpenItems] = useState({});

  useEffect(() => {
    close();
    // The main area is the scroller (the window never scrolls): a new page starts at its top.
    document.querySelector('.hj-main')?.scrollTo({ top: 0 });
  }, [loc.pathname, close]);
  useEffect(() => warmCommonPages(), []);
  useEffect(() => {
    // Scrolled down: the header board shrinks to one line (title · subtitle) so the filters stay and the list gets room.
    const main = document.querySelector('.hj-main');
    if (!main) return undefined;
    let on = false;
    let frame = 0;
    const check = () => {
      frame = 0;
      // Shrink only on pages with plenty to scroll, and grow back only at the very top: a gap wide enough that the
      // board changing size can never flip it back (that made the page flicker).
      const room = main.scrollHeight - main.clientHeight;
      const next = on ? main.scrollTop > 2 : main.scrollTop > 80 && room > 320;
      if (next !== on) {
        on = next;
        document.documentElement.toggleAttribute('data-scrolled', on);
      }
    };
    const onScroll = () => {
      if (!frame) frame = requestAnimationFrame(check);
    };
    main.addEventListener('scroll', onScroll, { passive: true });
    return () => {
      main.removeEventListener('scroll', onScroll);
      if (frame) cancelAnimationFrame(frame);
      document.documentElement.removeAttribute('data-scrolled');
    };
  }, []);
  useEffect(() => {
    const open = () => setCustomising(true); // "Arrange my menu" on My preferences
    window.addEventListener('hj:arrange-menu', open);
    return () => window.removeEventListener('hj:arrange-menu', open);
  }, []);
  // The sidebar counts (unread, waiting approvals, documents to sign): loaded once, then every minute, when the tab
  // comes back into view, and a moment after anything is changed (the API client announces writes). Not on every
  // page change, which used to cost three requests per click.
  useEffect(() => {
    let alive = true;
    let timer;
    const load = () => {
      if (document.hidden) return;
      notifApi
        .list({ limit: 1 })
        .then((r) => alive && setUnread(r.unread))
        .catch(() => undefined);
      // Anyone can be an approver through a flow (a named person or a group member), so the count is always loaded.
      workflowApi
        .inbox()
        .then((r) => alive && setPendingApprovals(r.items.length))
        .catch(() => undefined);
      if (user?.employeeId)
        esignApi
          .mine()
          .then((r) => alive && setToSign(r.requests.filter((x) => x.me?.myTurn).length))
          .catch(() => undefined);
    };
    const soon = () => {
      clearTimeout(timer);
      timer = setTimeout(load, 800);
    };
    load();
    const id = setInterval(load, 60_000);
    document.addEventListener('visibilitychange', load);
    window.addEventListener('hj:data-changed', soon);
    return () => {
      alive = false;
      clearInterval(id);
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', load);
      window.removeEventListener('hj:data-changed', soon);
    };
  }, [user?.employeeId]);

  const { on } = useFeatures();
  const featureOn = (f) => !f || f.some((k) => on(k));
  const groupOn = (g) =>
    !g ||
    (g === 'hub' && groupAccess.hub) ||
    (g === 'view' && groupAccess.view) ||
    (g === 'admin' && groupAccess.admin) ||
    (g === 'companies' && (groupAccess.admin || groupAccess.startGroup)) ||
    (g === 'transfer' && groupAccess.transfer);
  const visible = (i) =>
    (!i.roles || hasRole(...i.roles) || (i.badge === 'approvals' && pendingApprovals > 0)) &&
    (!i.employeeOnly || !!user?.employeeId) &&
    featureOn(i.features) &&
    groupOn(i.needs);
  // Everything this person may open (search uses this, so a hidden entry is still one search away)...
  const fullGroups = NAV_SECTIONS.map((g) => ({
    ...g,
    items: g.items
      .filter(visible)
      .map((i) => (i.children ? { ...i, children: i.children.filter(visible) } : i))
      .filter((i) => !i.children || i.children.length > 0),
  })).filter((g) => g.items.length > 0);
  // ...and the menu as they arranged it (My preferences): their shortcuts first, sections in their order, hidden left out.
  const hidden = new Set(navPrefs.hidden);
  const order = navPrefs.sectionOrder;
  const rank = (id) => (order.includes(id) ? order.indexOf(id) : order.length + NAV_SECTIONS.findIndex((x) => x.id === id));
  const arranged = fullGroups
    .map((g) => ({
      ...g,
      items: g.items
        .filter((i) => !hidden.has(i.to))
        .map((i) => (i.children ? { ...i, children: i.children.filter((c) => c.to === i.to || !hidden.has(c.to)) } : i)),
    }))
    .filter((g) => g.items.length > 0)
    .sort((a, b) => rank(a.id) - rank(b.id));
  const findEntry = (to) => {
    for (const g of fullGroups)
      for (const i of g.items) {
        if (i.to === to && (!i.children || i.children.length < 2))
          return { to: i.children?.[0]?.to ?? i.to, label: i.label, icon: i.icon, badge: i.badge };
        const c = (i.children ?? []).find((x) => x.to === to);
        if (c) return { to: c.to, label: c.label, icon: i.icon, badge: c.badge };
        if (i.to === to) return { to: i.to, label: i.label, icon: i.icon, badge: i.badge };
      }
    return null;
  };
  const shortcuts = navPrefs.pinned
    .map(findEntry)
    .filter(Boolean)
    .map((e) => ({ ...e, to: e.to, pinnedCopy: true }));
  const groups = shortcuts.length ? [{ id: 'shortcuts', title: 'My shortcuts', items: shortcuts }, ...arranged] : arranged;
  const allItems = groups.flatMap((g) => g.items);
  const current = activeLink(
    loc.pathname,
    arranged.flatMap((g) => g.items),
  );
  const account = ACCOUNT.filter(visible);
  const covered = new Set(allItems.flatMap((i) => [i.to, ...(i.children ?? []).map((c) => c.to)]));
  const jumps = JUMPS.filter((j) => !covered.has(j.to) && (!j.roles || hasRole(...j.roles)) && featureOn(j.features) && groupOn(j.needs));
  const badgeCount = (name) => (name === 'approvals' ? pendingApprovals : name === 'signatures' ? toSign : 0);

  const toggleSection = (id) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      saveCollapsed(next);
      return next;
    });

  const actions = useMemo(
    () =>
      [
        ...fullGroups.flatMap((g) =>
          g.items.flatMap((i) => [
            { ...i, group: g.title },
            ...(i.children ?? [])
              .filter((c) => c.to !== i.to)
              .map((c) => ({ ...c, icon: i.icon, group: `${g.title} · ${i.label}`, keywords: i.keywords })),
          ]),
        ),
        ...jumps.map((j) => ({ ...j, keywords: j.keywords ?? [] })),
        ...account.map((i) => ({ ...i, group: 'Account' })),
      ]
        .map((i) => {
          const Ico = i.icon;
          return {
            id: `${i.to}#${i.label}`,
            label: i.label,
            description: i.group,
            keywords: i.keywords ?? [],
            onClick: () => nav(i.to),
            leftSection: <Ico size={18} stroke={1.6} />,
          };
        })
        .concat(
          (myCompanies?.companies ?? [])
            .filter((c) => !c.active)
            .map((c) => ({
              id: `switch:${c.id}`,
              label: `Switch to ${c.name}`,
              description: `Company · ${c.code}`,
              keywords: ['company', 'switch', c.code],
              onClick: () => void switchTo(c.id).catch(() => undefined),
              leftSection: <IconBuildingSkyscraper size={18} stroke={1.6} />,
            })),
        ),
    [fullGroups.length, allItems.length, account.length, jumps.length, user?.id, on, activeCompany?.id, myCompanies],
  ); // eslint-disable-line react-hooks/exhaustive-deps

  useHotkeys([['mod+K', () => spotlight.open()]]);

  const initials = (user?.name ?? '?')
    .split(/\s+/)
    .map((p) => p[0])
    .slice(0, 2)
    .join('')
    .toUpperCase();

  const badge = (name) => {
    const n = badgeCount(name);
    return n > 0 ? (
      <Badge size="sm" variant="filled" color={name === 'signatures' ? 'orange' : 'blue'} radius="xl">
        {n > 99 ? '99+' : n}
      </Badge>
    ) : null;
  };

  const entry = (i) => {
    const Ico = i.icon;
    const here = i.pinnedCopy ? loc.pathname === i.to : current?.item === i;
    if (!i.children || i.children.length < 2) {
      const to = i.children?.[0]?.to ?? i.to;
      return (
        <NavLink
          key={(i.pinnedCopy ? 'pin:' : '') + i.to}
          component={Link}
          to={to}
          className="hj-nav-link"
          label={i.label}
          active={here}
          leftSection={<Ico size={17} stroke={1.6} />}
          rightSection={i.badge ? badge(i.badge) : null}
        />
      );
    }
    const opened = openItems[i.to] ?? here;
    return (
      <NavLink
        key={i.to}
        className="hj-nav-link"
        label={i.label}
        active={here && !opened}
        opened={opened}
        onChange={(o) => setOpenItems((x) => ({ ...x, [i.to]: o }))}
        disableRightSectionRotation
        leftSection={<Ico size={17} stroke={1.6} />}
        rightSection={
          <Group gap={4} wrap="nowrap">
            {i.badge && !opened ? badge(i.badge) : null}
            <IconChevronDown
              size={14}
              stroke={1.8}
              style={{ transform: opened ? 'rotate(180deg)' : 'none', transition: 'transform 150ms', color: 'var(--hj-side-muted)' }}
            />
          </Group>
        }
        childrenOffset={26}
      >
        {i.children.map((c) => (
          <NavLink
            key={c.to}
            component={Link}
            to={c.to}
            className="hj-nav-link hj-nav-sub"
            label={c.label}
            active={here && current?.to === c.to}
            rightSection={c.badge ? badge(c.badge) : null}
          />
        ))}
      </NavLink>
    );
  };

  return (
    <AppShell
      header={{ height: 52, collapsed: !mobile }}
      footer={{ height: 64, collapsed: !mobile }}
      navbar={{ width: 252, breakpoint: 'sm', collapsed: { mobile: !opened } }}
      padding={0}
    >
      <AppShell.Header withBorder>
        <Group h="100%" px="sm" justify="space-between" wrap="nowrap">
          <Group gap="xs" wrap="nowrap">
            <Burger opened={opened} onClick={toggle} size="sm" aria-label="Open menu" />
            <Brand height={18} />
          </Group>
          <Group gap={4} wrap="nowrap" style={{ minWidth: 0 }}>
            <CompanySwitcher compact />
            <ActionIcon variant="subtle" color="gray" onClick={() => spotlight.open()} aria-label="Search">
              <IconSearch size={18} />
            </ActionIcon>
          </Group>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar className="hj-nav" p={10}>
        <AppShell.Section>
          <Group justify="space-between" wrap="nowrap" px={4} pt={2} pb={10}>
            <Link to="/" aria-label="Home" style={{ display: 'inline-flex', minWidth: 0, textDecoration: 'none', color: 'inherit' }}>
              <Brand height={20} />
            </Link>
            <NotificationsBell unread={unread} onUnread={setUnread} />
          </Group>
          {mobile ? null : (
            <Box mb={8}>
              <CompanySwitcher />
            </Box>
          )}
          <UnstyledButton className="hj-search" onClick={() => spotlight.open()} aria-label="Search pages">
            <IconSearch size={15} stroke={1.8} /> Search or jump to
            <span className="hj-kbd">⌘K</span>
          </UnstyledButton>
        </AppShell.Section>

        <AppShell.Section grow component={ScrollArea} type="scroll" mt={6} mx={-4} px={4}>
          {groups.map((g) => {
            const shut = collapsed.has(g.id) && !g.items.includes(current?.item);
            return (
              <Box key={g.id} mb={4}>
                {groups.length > 1 ? (
                  <UnstyledButton
                    className="hj-nav-section"
                    onClick={() => toggleSection(g.id)}
                    aria-expanded={!shut}
                    style={{ display: 'flex', width: '100%', alignItems: 'center', justifyContent: 'space-between' }}
                  >
                    <span>{g.title}</span>
                    <IconChevronDown
                      size={12}
                      stroke={2}
                      style={{ transform: shut ? 'rotate(-90deg)' : 'none', transition: 'transform 150ms' }}
                    />
                  </UnstyledButton>
                ) : (
                  <Box h={8} />
                )}
                {shut ? null : <Stack gap={1}>{g.items.map(entry)}</Stack>}
              </Box>
            );
          })}
        </AppShell.Section>
        <AppShell.Section pt={8} style={{ borderTop: '1px solid var(--hj-line)' }}>
          <Menu position="top-start" width={232} shadow="md" offset={6}>
            <Menu.Target>
              <UnstyledButton w="100%" p={6} style={{ borderRadius: 8 }} aria-label="Account menu">
                <Group gap={10} wrap="nowrap">
                  <Avatar size={30} radius="xl" color="brand" variant="light">
                    {initials}
                  </Avatar>
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <Text size="sm" fw={500} truncate lh={1.25}>
                      {user?.name}
                    </Text>
                    <Text size="xs" c="dimmed" truncate lh={1.25}>
                      {user?.email}
                    </Text>
                  </div>
                  <IconSelector size={15} color="var(--hj-muted)" />
                </Group>
              </UnstyledButton>
            </Menu.Target>
            <Menu.Dropdown>
              <Menu.Label>
                Signed in as {user?.roles.join(', ')}
                {activeCompany ? ` in ${activeCompany.code}` : ''}
              </Menu.Label>
              {account.map((i) => {
                const Ico = i.icon;
                return (
                  <Menu.Item key={i.to} component={Link} to={i.to} leftSection={<Ico size={16} stroke={1.6} />}>
                    {i.label}
                  </Menu.Item>
                );
              })}
              <Menu.Item
                leftSection={colorScheme === 'dark' ? <IconSun size={16} stroke={1.6} /> : <IconMoon size={16} stroke={1.6} />}
                onClick={() => setAppearance({ scheme: colorScheme === 'dark' ? 'light' : 'dark' })}
              >
                {colorScheme === 'dark' ? 'Light mode' : 'Dark mode'}
              </Menu.Item>
              <Menu.Item leftSection={<IconPalette size={16} stroke={1.6} />} component={Link} to="/me/preferences">
                Appearance & menu
              </Menu.Item>
              <Menu.Item leftSection={<IconLayoutSidebar size={16} stroke={1.6} />} onClick={() => setCustomising(true)}>
                Arrange my menu
              </Menu.Item>
              <Box px={10} py={6}>
                <LanguageSwitch fullWidth />
              </Box>
              <Menu.Divider />
              <Menu.Item
                color="red"
                leftSection={<IconLogout size={16} stroke={1.6} />}
                onClick={async () => {
                  await logout();
                  nav('/login');
                }}
              >
                Sign out
              </Menu.Item>
            </Menu.Dropdown>
          </Menu>
        </AppShell.Section>
      </AppShell.Navbar>

      <NavCustomizer opened={customising} onClose={() => setCustomising(false)} groups={fullGroups} />
      {mobile ? (
        <AppShell.Footer className="hj-tabbar" withBorder>
          {(user?.employeeId
            ? [
                { to: '/', label: 'Home', icon: IconHome },
                { to: '/me/attendance', label: 'Attendance', icon: IconClockHour4 },
                { to: '/me/leave', label: 'Leave', icon: IconBeach },
                { to: '/me/payslips', label: 'Payslips', icon: IconReceipt2 },
                { to: '/me/profile', label: 'Me', icon: IconUserCircle },
              ]
            : [
                { to: '/dashboard', label: 'Dashboard', icon: IconLayoutDashboard },
                { to: '/approvals', label: 'Approvals', icon: IconListCheck, count: pendingApprovals },
                { to: '/employees', label: 'Employees', icon: IconUsers },
                { to: '#search', label: 'Search', icon: IconSearch },
                { to: '/me/profile', label: 'Me', icon: IconUserCircle },
              ]
          ).map((t) => {
            const Ico = t.icon;
            const here = t.to === '/' ? loc.pathname === '/' : t.to !== '#search' && isActive(loc.pathname, t.to);
            return t.to === '#search' ? (
              <UnstyledButton key={t.to} className="hj-tab" onClick={() => spotlight.open()}>
                <Ico size={22} stroke={1.7} />
                <span>{t.label}</span>
              </UnstyledButton>
            ) : (
              <UnstyledButton
                key={t.to}
                component={Link}
                to={t.to}
                className="hj-tab"
                data-active={here || undefined}
                aria-current={here ? 'page' : undefined}
              >
                <Indicator disabled={!t.count} size={8} offset={2} color="red">
                  <Ico size={22} stroke={here ? 2 : 1.7} />
                </Indicator>
                <span>{t.label}</span>
              </UnstyledButton>
            );
          })}
        </AppShell.Footer>
      ) : null}
      <AppShell.Main className="hj-main">
        <OfflineBanner />
        <Suspense
          fallback={
            <div className="hj-page">
              <PageSkeleton />
            </div>
          }
        >
          <div className="hj-page">
            <Outlet />
          </div>
          <PopupNotices />
        </Suspense>
      </AppShell.Main>

      <Spotlight
        actions={actions}
        nothingFound="No matching page"
        highlightQuery
        shortcut={null}
        searchProps={{ leftSection: <IconSearch size={18} stroke={1.6} />, placeholder: 'Search pages and actions' }}
        limit={12}
      />
    </AppShell>
  );
}
