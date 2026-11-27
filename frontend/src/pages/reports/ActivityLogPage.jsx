import { Alert, Anchor, Badge, Button, Group, Paper, Select, Stack, Text, TextInput } from '@mantine/core';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { insightsApi } from '../../api/dashboardCards';
import { SectionTitle } from '../../components/PageHeader';
import { relativeTime } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

const AREA_COLOR = { people: 'blue', pay: 'teal', time: 'orange', hiring: 'grape', settings: 'gray' };

/** Who did what, and when: every change made in the company, in plain words. */
export default function ActivityLogPage() {
  const [f, setF] = useState({ person: null, area: null, from: '', to: '' });
  const query = Object.fromEntries(Object.entries(f).filter(([, v]) => v));
  const q = useQuery(() => insightsApi.activity(query), [f.person, f.area, f.from, f.to]);
  const [extra, setExtra] = useState([]);
  const [next, setNext] = useState(undefined);
  const items = [...(q.data?.items ?? []), ...extra];
  const nextId = next === undefined ? q.data?.next : next;
  const set = (patch) => {
    setExtra([]);
    setNext(undefined);
    setF((x) => ({ ...x, ...patch }));
  };
  const more = async () => {
    try {
      const r = await insightsApi.activity({ ...query, before: nextId });
      setExtra((x) => [...x, ...r.items]);
      setNext(r.next);
    } catch (e) {
      toast.err(e);
    }
  };
  return (
    <Stack gap="md">
      <SectionTitle hint="Everything people changed in Hajiri, newest first. The record cannot be edited or deleted, so it is a reliable history.">
        Activity log
      </SectionTitle>
      <Group gap="xs">
        <Select
          size="xs"
          w={200}
          placeholder="Anyone"
          clearable
          searchable
          aria-label="Person"
          data={q.data?.people ?? []}
          value={f.person}
          onChange={(v) => set({ person: v })}
        />
        <Select
          size="xs"
          w={170}
          placeholder="Every area"
          clearable
          aria-label="Area"
          data={q.data?.areas ?? []}
          value={f.area}
          onChange={(v) => set({ area: v })}
        />
        <TextInput size="xs" type="date" aria-label="From" value={f.from} onChange={(e) => set({ from: e.currentTarget.value })} />
        <TextInput size="xs" type="date" aria-label="To" value={f.to} onChange={(e) => set({ to: e.currentTarget.value })} />
      </Group>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      <Paper withBorder radius="md">
        <Stack gap={0}>
          {items.map((i) => (
            <Group key={i.id} justify="space-between" wrap="nowrap" px="md" py={8} style={{ borderBottom: '1px solid var(--mantine-color-default-border)' }}>
              <Group gap="xs" wrap="nowrap" style={{ minWidth: 0 }}>
                {i.area ? (
                  <Badge size="xs" variant="light" color={AREA_COLOR[i.area]}>
                    {(q.data?.areas ?? []).find((a) => a.value === i.area)?.label}
                  </Badge>
                ) : null}
                <Text size="sm" truncate>
                  {i.link ? (
                    <Anchor component={Link} to={i.link} inherit>
                      {i.text}
                    </Anchor>
                  ) : (
                    i.text
                  )}
                </Text>
              </Group>
              <Text size="xs" c="dimmed" style={{ flex: 'none' }} title={new Date(i.at).toLocaleString()}>
                {relativeTime(i.at)}
              </Text>
            </Group>
          ))}
          {!q.loading && !items.length ? (
            <Text size="sm" c="dimmed" ta="center" py="lg">
              Nothing found.
            </Text>
          ) : null}
        </Stack>
      </Paper>
      {nextId ? (
        <Button variant="default" style={{ alignSelf: 'center' }} onClick={more}>
          Show older
        </Button>
      ) : null}
    </Stack>
  );
}
