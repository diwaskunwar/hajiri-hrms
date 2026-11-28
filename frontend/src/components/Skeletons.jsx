import { Skeleton, Table } from '@mantine/core';

/** While a page's code loads: the shape of a page (header band, three cards, a block) instead of a spinner. */
export function PageSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading">
      <Skeleton height={96} radius={22} mb={24} />
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 16, marginBottom: 16 }}>
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} height={130} radius={20} />
        ))}
      </div>
      <Skeleton height={260} radius={18} />
    </div>
  );
}

/** Table rows while the first data arrives. */
export function RowSkeletons({ cols, rows = 5 }) {
  return Array.from({ length: rows }, (_, r) => (
    <Table.Tr key={r} aria-hidden>
      {Array.from({ length: cols }, (_, c) => (
        <Table.Td key={c}>
          <Skeleton height={12} radius={6} width={c === 0 ? '70%' : '50%'} />
        </Table.Td>
      ))}
    </Table.Tr>
  ));
}
