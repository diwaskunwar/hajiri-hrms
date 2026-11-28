import { Alert, Group, Paper, SimpleGrid, Stack, Table, Text, TextInput } from '@mantine/core';
import { useState } from 'react';
import { talent } from '../../api/talent';
import { ChartCard } from '../../components/charts/ChartCard';
import { HBars } from '../../components/charts/Charts';
import { SectionTitle } from '../../components/PageHeader';
import { addDays, todayNpt } from '../../lib/format';
import { useQuery } from '../../lib/useQuery';

/** How hiring is going: speed, offer acceptance, which sources bring hires, where candidates drop out. */
export default function HiringAnalyticsPage() {
  const [from, setFrom] = useState(addDays(todayNpt(), -365));
  const [to, setTo] = useState(todayNpt());
  const q = useQuery(() => talent.hiringAnalytics({ from, to }), [from, to]);
  const d = q.data;
  const s = d?.summary;
  return (
    <Stack gap="md">
      <SectionTitle
        hint="Counted over applications made in the period. Time to fill runs from a job's publication to its first hire."
        actions={
          <Group gap="xs">
            <TextInput size="xs" type="date" aria-label="From" value={from} onChange={(e) => setFrom(e.currentTarget.value)} />
            <TextInput size="xs" type="date" aria-label="To" value={to} onChange={(e) => setTo(e.currentTarget.value)} />
          </Group>
        }
      >
        Hiring analytics
      </SectionTitle>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      {s ? (
        <SimpleGrid cols={{ base: 2, sm: 3, lg: 6 }}>
          <Kpi label="Applications" value={s.applications} />
          <Kpi label="Hires" value={s.hires} />
          <Kpi label="Days to hire" value={s.medianDaysToHire ?? '—'} hint="median, application to hire" />
          <Kpi label="Days to fill" value={s.medianDaysToFill ?? '—'} hint="median, job published to first hire" />
          <Kpi label="Offers made" value={s.offersMade} hint={`${s.offersAccepted} accepted, ${s.offersDeclined} declined`} />
          <Kpi label="Offer acceptance" value={s.offerAcceptance == null ? '—' : `${s.offerAcceptance}%`} />
        </SimpleGrid>
      ) : null}
      {d ? (
        <SimpleGrid cols={{ base: 1, md: 2 }}>
          <ChartCard title="Candidates reaching each stage" subtitle="Applications that got at least this far" empty={!d.funnel.length}>
            <HBars data={d.funnel.map((f) => ({ label: f.stage, value: f.count }))} max={12} />
          </ChartCard>
          <ChartCard title="Sources" subtitle="Applications, and how many became hires" empty={!d.sources.length}>
            <Table verticalSpacing={6} fz="sm">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Source</Table.Th>
                  <Table.Th ta="right">Applications</Table.Th>
                  <Table.Th ta="right">Hires</Table.Th>
                  <Table.Th ta="right">Conversion</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {d.sources.map((r) => (
                  <Table.Tr key={r.source}>
                    <Table.Td>{r.label}</Table.Td>
                    <Table.Td ta="right">{r.applications}</Table.Td>
                    <Table.Td ta="right">{r.hires}</Table.Td>
                    <Table.Td ta="right">{r.conversion}%</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </ChartCard>
        </SimpleGrid>
      ) : null}
      {d?.openRequisitions.length ? (
        <Paper withBorder radius="md" p="md">
          <Text fw={600} size="sm" mb="xs">
            Approved requisitions not filled yet
          </Text>
          <Table verticalSpacing={6} fz="sm">
            <Table.Tbody>
              {d.openRequisitions.map((r) => (
                <Table.Tr key={r.id}>
                  <Table.Td>{r.title}</Table.Td>
                  <Table.Td ta="right">
                    {r.filled} of {r.headcount} filled
                  </Table.Td>
                  <Table.Td ta="right" c={r.ageDays > 60 ? 'red' : 'dimmed'}>
                    {r.ageDays == null ? '' : `${r.ageDays} days since approval`}
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Paper>
      ) : null}
    </Stack>
  );
}

function Kpi({ label, value, hint }) {
  return (
    <Paper withBorder radius="md" p="sm">
      <Text size="xs" c="dimmed">
        {label}
      </Text>
      <Text fw={700} size="xl">
        {value}
      </Text>
      {hint ? (
        <Text size="xs" c="dimmed">
          {hint}
        </Text>
      ) : null}
    </Paper>
  );
}
