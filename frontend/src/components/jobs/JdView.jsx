import { Stack, Table, Text } from '@mantine/core';

/** A job description as people read it: purpose, responsibilities, requirements and KPIs. */
export function JdView({ jd }) {
  return (
    <Stack gap="md">
      <div>
        <Text fw={600} size="lg">
          {jd.title}
        </Text>
        {jd.summary ? (
          <Text size="sm" style={{ whiteSpace: 'pre-wrap' }}>
            {jd.summary}
          </Text>
        ) : null}
      </div>
      {[
        ['Responsibilities', jd.responsibilities],
        ['Requirements', jd.requirements],
      ].map(([label, items]) =>
        items.length ? (
          <div key={label}>
            <Text fw={600} size="sm" mb={4}>
              {label}
            </Text>
            <Stack gap={2} component="ul" style={{ margin: 0, paddingLeft: 18 }}>
              {items.map((x, i) => (
                <Text key={i} size="sm" component="li">
                  {x}
                </Text>
              ))}
            </Stack>
          </div>
        ) : null,
      )}
      {jd.kpis.length ? (
        <div>
          <Text fw={600} size="sm" mb={4}>
            Key performance indicators
          </Text>
          <Table withRowBorders={false} verticalSpacing={2} fz="sm">
            <Table.Tbody>
              {jd.kpis.map((k, i) => (
                <Table.Tr key={i}>
                  <Table.Td>{k.title}</Table.Td>
                  <Table.Td c="dimmed">{k.target ?? ''}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </div>
      ) : null}
    </Stack>
  );
}
