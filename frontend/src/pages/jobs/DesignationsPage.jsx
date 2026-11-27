import { Alert, Paper, ScrollArea, Select, Stack, Table, Text } from '@mantine/core';
import { jobs, money } from '../../api/jobs';
import { SectionTitle } from '../../components/PageHeader';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

/** Which family and grade each designation sits in. Designations themselves are edited under Org structure. */
export default function DesignationsPage() {
  const q = useQuery(() => jobs.catalogue(), []);
  const grades = q.data?.grades ?? [];
  const families = q.data?.families ?? [];
  const rows = q.data?.designations ?? [];
  const place = async (d, body) => {
    try {
      await jobs.place(d.id, body);
      toast.ok(`${d.nameEn} updated.`);
      await q.reload();
    } catch (e) {
      toast.err(e);
    }
  };
  return (
    <Stack gap="md">
      <SectionTitle hint="Placing a designation in a grade sets its grade for promotions too. Add or rename designations under Employees, Org structure.">
        Designations in the job catalogue
      </SectionTitle>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      <Paper withBorder radius="md">
        <ScrollArea>
          <Table verticalSpacing="xs" miw={720}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Designation</Table.Th>
                <Table.Th w={220}>Job family</Table.Th>
                <Table.Th w={260}>Grade</Table.Th>
                <Table.Th ta="right">People</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.map((d) => {
                const g = grades.find((x) => x.id === d.gradeId);
                return (
                  <Table.Tr key={d.id} style={{ opacity: d.active ? 1 : 0.55 }}>
                    <Table.Td>
                      <Text size="sm" fw={500}>
                        {d.nameEn}
                      </Text>
                      <Text size="xs" c="dimmed">
                        {d.code}
                        {d.jobLevel ? ` · level ${d.jobLevel}` : ''}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Select
                        size="xs"
                        aria-label={`Family of ${d.nameEn}`}
                        placeholder="None"
                        clearable
                        data={families.map((f) => ({ value: f.id, label: f.nameEn }))}
                        value={d.familyId}
                        onChange={(v) => place(d, { familyId: v })}
                      />
                    </Table.Td>
                    <Table.Td>
                      <Select
                        size="xs"
                        aria-label={`Grade of ${d.nameEn}`}
                        placeholder={d.gradeText && !d.gradeId ? `"${d.gradeText}" (not linked)` : 'None'}
                        clearable
                        data={grades.map((x) => ({ value: x.id, label: `${x.code} ${x.nameEn}` }))}
                        value={d.gradeId}
                        onChange={(v) => place(d, { gradeId: v })}
                      />
                      {g?.payMin ? (
                        <Text size="xs" c="dimmed" mt={2}>
                          {money(g.payMin)} to {money(g.payMax)}
                        </Text>
                      ) : null}
                    </Table.Td>
                    <Table.Td ta="right">{d.headcount}</Table.Td>
                  </Table.Tr>
                );
              })}
            </Table.Tbody>
          </Table>
        </ScrollArea>
      </Paper>
      {!q.loading && !rows.length ? (
        <Text size="sm" c="dimmed">
          No designations yet. Add them under Employees, Org structure.
        </Text>
      ) : null}
    </Stack>
  );
}
