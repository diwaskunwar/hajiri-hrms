import { Alert, Badge, Group, Paper, SegmentedControl, Select, SimpleGrid, Stack, Table, Text, Tooltip } from '@mantine/core';
import { useState } from 'react';
import { talent } from '../../api/talent';
import { EmptyState } from '../../components/EmptyState';
import { SectionTitle } from '../../components/PageHeader';
import { PageToolbar } from '../../components/PageToolbar';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

const TONE = {
  '3-3': 'teal',
  '2-3': 'green',
  '3-2': 'green',
  '1-3': 'yellow',
  '2-2': 'blue',
  '3-1': 'blue',
  '1-2': 'orange',
  '2-1': 'gray',
  '1-1': 'red',
};
const POTENTIAL = [
  { value: '1', label: 'Low' },
  { value: '2', label: 'Medium' },
  { value: '3', label: 'High' },
];

/** Performance (review rating) against potential (HR's call) for one review cycle. */
export default function NineBoxPage() {
  const [cycle, setCycle] = useState(null);
  const q = useQuery(() => talent.nineBox(cycle), [cycle]);
  const d = q.data;
  const setPotential = async (reviewId, v) => {
    try {
      await talent.setPotential(reviewId, v ? Number(v) : null);
      await q.reload();
    } catch (e) {
      toast.err(e);
    }
  };
  if (q.error) return <Alert color="red">{q.error}</Alert>;
  if (d && !d.cycles.length)
    return <EmptyState title="No review cycles yet" hint="Run a review cycle first; the 9-box uses its ratings." />;
  // Rows from high potential (top) to low; columns from low performance (left) to high.
  const grid = d ? [3, 2, 1].map((pot) => [1, 2, 3].map((perf) => d.boxes.find((b) => b.potential === pot && b.performance === perf))) : [];
  const everyone = d ? [...d.boxes.flatMap((b) => b.people), ...d.unplaced].sort((a, b) => a.name.localeCompare(b.name)) : [];
  return (
    <Stack gap="md">
      <SectionTitle hint="Performance is the review's final rating (low under 2.5, high from 3.75). Potential is HR's judgement, set below during calibration. Use it to plan development and succession, not as a rating.">
        9-box talent grid
      </SectionTitle>
      {d ? (
        <PageToolbar>
          <Select
            size="xs"
            aria-label="Review cycle"
            w={220}
            data={d.cycles.map((c) => ({ value: c.id, label: c.name }))}
            value={d.cycleId}
            onChange={(v) => v && setCycle(v)}
            allowDeselect={false}
          />
        </PageToolbar>
      ) : null}
      {d ? (
        <Group align="stretch" gap="xs" wrap="nowrap">
          <Stack justify="space-around" w={24}>
            <Text size="xs" c="dimmed" style={{ writingMode: 'vertical-rl', transform: 'rotate(180deg)' }}>
              Potential →
            </Text>
          </Stack>
          <Stack gap="xs" style={{ flex: 1 }}>
            {grid.map((row, r) => (
              <SimpleGrid key={r} cols={3} spacing="xs">
                {row.map((b) => (
                  <Paper
                    key={`${b.performance}-${b.potential}`}
                    withBorder
                    radius="md"
                    p="sm"
                    mih={120}
                    style={{ borderTop: `3px solid var(--mantine-color-${TONE[`${b.performance}-${b.potential}`]}-5)` }}
                  >
                    <Group justify="space-between" mb={4}>
                      <Tooltip label={b.hint} multiline w={240}>
                        <Text size="sm" fw={600}>
                          {b.label}
                        </Text>
                      </Tooltip>
                      <Badge size="sm" variant="light" color={TONE[`${b.performance}-${b.potential}`]}>
                        {b.people.length}
                      </Badge>
                    </Group>
                    <Stack gap={2}>
                      {b.people.map((p) => (
                        <Text key={p.reviewId} size="xs">
                          {p.name}
                          <Text span c="dimmed" size="xs">
                            {' '}
                            · {p.rating}
                          </Text>
                        </Text>
                      ))}
                    </Stack>
                  </Paper>
                ))}
              </SimpleGrid>
            ))}
            <Text size="xs" c="dimmed" ta="center">
              Performance →
            </Text>
          </Stack>
        </Group>
      ) : null}
      {everyone.length ? (
        <Paper withBorder radius="md">
          <Table verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Employee</Table.Th>
                <Table.Th ta="right">Rating</Table.Th>
                <Table.Th w={260}>Potential</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {everyone.map((p) => (
                <Table.Tr key={p.reviewId}>
                  <Table.Td>
                    <Text size="sm">{p.name}</Text>
                    <Text size="xs" c="dimmed">
                      {p.empCode}
                      {p.designation ? ` · ${p.designation}` : ''}
                    </Text>
                  </Table.Td>
                  <Table.Td ta="right">
                    {p.rating ?? (
                      <Text span size="xs" c="dimmed">
                        not rated
                      </Text>
                    )}
                  </Table.Td>
                  <Table.Td>
                    <SegmentedControl
                      size="xs"
                      aria-label={`Potential of ${p.name}`}
                      data={POTENTIAL}
                      value={p.potential ? String(p.potential) : ''}
                      onChange={(v) => setPotential(p.reviewId, v)}
                    />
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
