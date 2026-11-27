import { Badge, Group, Paper, Stack, Text, ThemeIcon, UnstyledButton } from '@mantine/core';
import {
  IconAlertTriangle,
  IconBriefcase,
  IconBuildingBank,
  IconCalendarDue,
  IconChecklist,
  IconCoins,
  IconFileCertificate,
  IconFileInvoice,
  IconLayoutKanban,
  IconListCheck,
  IconSignature,
  IconUserCheck,
  IconUserEdit,
} from '@tabler/icons-react';
import { Link } from 'react-router-dom';
import { get } from '../api/client';
import { fmtDate } from '../lib/format';
import { useQuery } from '../lib/useQuery';

const ICON = {
  approvals: IconListCheck,
  sign: IconSignature,
  task: IconLayoutKanban,
  onboarding: IconChecklist,
  change_requests: IconUserEdit,
  documents: IconFileCertificate,
  probation: IconUserCheck,
  payroll_approval: IconListCheck,
  bank_file: IconBuildingBank,
  deadline: IconCalendarDue,
  journals: IconFileInvoice,
  jd: IconBriefcase,
  merit: IconCoins,
};
const COLOR = { overdue: 'red', soon: 'orange', normal: 'blue' };

/** Everything waiting for me across modules (GET /dashboard/inbox): the first thing on every dashboard. */
export function InboxCard({ title = 'Waiting for you', limit = 8 }) {
  const q = useQuery(() => get('/dashboard/inbox'), []);
  const items = q.data?.items ?? [];
  if (q.loading && !q.data) return null;
  return (
    <Paper withBorder radius="md" p="md">
      <Group justify="space-between" mb={items.length ? 'xs' : 0}>
        <Text fw={600}>{title}</Text>
        {items.length ? (
          <Badge variant="filled" color={items.some((i) => i.urgency === 'overdue') ? 'red' : 'blue'} radius="xl">
            {q.data.total}
          </Badge>
        ) : null}
      </Group>
      {!items.length ? (
        <Text size="sm" c="dimmed">
          You're all caught up.
        </Text>
      ) : (
        <Stack gap={2}>
          {items.slice(0, limit).map((i, n) => {
            const Ico = ICON[i.kind] ?? IconAlertTriangle;
            return (
              <UnstyledButton key={n} component={Link} to={i.link} className="hj-inbox-row" style={{ borderRadius: 6, padding: '6px 4px' }}>
                <Group gap="sm" wrap="nowrap">
                  <ThemeIcon size={28} radius="md" variant="light" color={COLOR[i.urgency]}>
                    <Ico size={16} stroke={1.7} />
                  </ThemeIcon>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <Text size="sm" fw={500} truncate>
                      {i.title}
                    </Text>
                    {i.detail ? (
                      <Text size="xs" c="dimmed" truncate>
                        {i.detail}
                      </Text>
                    ) : null}
                  </div>
                  {i.due ? (
                    <Text size="xs" c={i.urgency === 'overdue' ? 'red' : 'dimmed'} style={{ whiteSpace: 'nowrap' }}>
                      {i.urgency === 'overdue' ? 'Overdue · ' : 'Due '}
                      {fmtDate(i.due)}
                    </Text>
                  ) : null}
                </Group>
              </UnstyledButton>
            );
          })}
          {items.length > limit ? (
            <Text size="xs" c="dimmed" mt={4}>
              and {items.length - limit} more
            </Text>
          ) : null}
        </Stack>
      )}
    </Paper>
  );
}
