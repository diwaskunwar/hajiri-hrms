import { Alert, Badge, Paper, ScrollArea, SegmentedControl, Stack, Table, Text } from '@mantine/core';
import { useState } from 'react';
import { jobs, money } from '../../api/jobs';
import { SectionTitle } from '../../components/PageHeader';
import { useQuery } from '../../lib/useQuery';
import { PageToolbar } from '../../components/PageToolbar';

const POSITION = {
  below: { label: 'Below band', color: 'orange' },
  within: { label: 'Within band', color: 'green' },
  above: { label: 'Above band', color: 'grape' },
};

/** Everyone on a monthly salary against their grade's band. */
export default function PayBandsPage() {
  const q = useQuery(() => jobs.payBands(), []);
  const [show, setShow] = useState('all');
  const rows = (q.data?.rows ?? []).filter((r) => show === 'all' || (show === 'none' ? !r.position : r.position === show));
  const s = q.data?.summary;
  return (
    <Stack gap="md">
      <SectionTitle hint="Basic salary in force today against the band of the person's designation grade. Compa-ratio 1.00 is the midpoint.">
        Pay positioning
      </SectionTitle>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      <PageToolbar>
        <SegmentedControl
          size="xs"
          value={show}
          onChange={setShow}
          data={[
            { value: 'all', label: `Everyone${s ? ` (${s.people})` : ''}` },
            { value: 'below', label: `Below band${s ? ` (${s.below})` : ''}` },
            { value: 'above', label: `Above band${s ? ` (${s.above})` : ''}` },
            { value: 'none', label: `No band${s ? ` (${s.noBand})` : ''}` },
          ]}
        />
      </PageToolbar>
      <Paper withBorder radius="md">
        <ScrollArea>
          <Table verticalSpacing="xs" miw={760}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Employee</Table.Th>
                <Table.Th>Grade</Table.Th>
                <Table.Th ta="right">Basic</Table.Th>
                <Table.Th ta="right">Band</Table.Th>
                <Table.Th ta="right">Compa-ratio</Table.Th>
                <Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.map((r) => (
                <Table.Tr key={r.employeeId}>
                  <Table.Td>
                    <Text size="sm" fw={500}>
                      {r.name}
                    </Text>
                    <Text size="xs" c="dimmed">
                      {r.empCode}
                      {r.designation ? ` · ${r.designation}` : ''}
                    </Text>
                  </Table.Td>
                  <Table.Td>{r.grade ?? '—'}</Table.Td>
                  <Table.Td ta="right">{money(r.basic)}</Table.Td>
                  <Table.Td ta="right">
                    <Text size="xs">{r.payMin ? `${money(r.payMin)} – ${money(r.payMax)}` : '—'}</Text>
                  </Table.Td>
                  <Table.Td ta="right">{r.compaRatio ? Number(r.compaRatio).toFixed(2) : '—'}</Table.Td>
                  <Table.Td>
                    {r.position ? (
                      <Badge size="sm" variant="light" color={POSITION[r.position].color}>
                        {POSITION[r.position].label}
                      </Badge>
                    ) : null}
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </ScrollArea>
      </Paper>
    </Stack>
  );
}
