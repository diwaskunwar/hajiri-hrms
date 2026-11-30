import { Alert, Badge, Button, Group, Paper, Stack, Text } from '@mantine/core';
import { IconCircleCheck, IconDownload, IconFileText, IconSignature } from '@tabler/icons-react';
import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { nptDateOf } from '../../api/documents';
import { esign, STATUS } from '../../api/esign';
import { EmptyState } from '../../components/EmptyState';
import { SectionTitle } from '../../components/PageHeader';
import { SignDocument } from '../../components/esign/SignDocument';
import { fmtDate } from '../../lib/format';
import { useQuery } from '../../lib/useQuery';

const ICON = { size: 16, stroke: 1.6 };

/** Documents HR sent me to sign: waiting ones first, then signed copies to download. */
export default function MySigningPage() {
  const q = useQuery(() => esign.mine(), []);
  // A signing link HR copied (?doc=<id>) opens that document straight away.
  const [params, setParams] = useSearchParams();
  const [open, setOpenState] = useState(params.get('doc'));
  const setOpen = (v) => {
    setOpenState(v);
    if (!v && params.get('doc')) setParams({}, { replace: true });
  };
  const list = q.data?.requests ?? [];
  const waiting = list.filter((r) => r.me?.myTurn).length;

  return (
    <Stack gap="md">
      <SectionTitle {...(waiting ? { hint: `${waiting} waiting for your signature` } : {})}>Sign documents</SectionTitle>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      {!q.loading && !list.length ? (
        <EmptyState
          icon={<IconSignature size={28} stroke={1.4} />}
          title="Nothing to sign"
          hint="Documents HR sends you to sign appear here."
        />
      ) : null}
      <Stack gap="xs">
        {list.map((r) => {
          const turn = r.me?.myTurn;
          return (
            <Paper key={r.id} withBorder radius="md" p="sm" style={turn ? { borderColor: 'var(--mantine-color-orange-4)' } : undefined}>
              <Group justify="space-between" wrap="wrap" gap="xs">
                <Group gap={10} wrap="nowrap" style={{ minWidth: 0 }}>
                  <IconFileText size={22} stroke={1.5} color="var(--hj-hydro)" />
                  <div style={{ minWidth: 0 }}>
                    <Text size="sm" fw={600}>
                      {r.title}
                    </Text>
                    <Text size="xs" c="dimmed">
                      Sent {fmtDate(nptDateOf(r.sentAt))} · {r.signed} of {r.total} signed
                      {r.dueOn ? ` · due ${fmtDate(r.dueOn)}` : ''}
                    </Text>
                  </div>
                </Group>
                <Group gap="xs">
                  {r.me?.role === 'view' && r.status !== 'completed' ? (
                    <Badge color="gray" variant="light">
                      Copy for you
                    </Badge>
                  ) : null}
                  {r.status === 'completed' ? (
                    <Button
                      component="a"
                      href={esign.signedUrl(r.id, true)}
                      size="xs"
                      variant="light"
                      leftSection={<IconDownload {...ICON} />}
                    >
                      Signed copy
                    </Button>
                  ) : r.me?.status === 'signed' ? (
                    <Badge color="green" variant="light" leftSection={<IconCircleCheck size={12} />}>
                      You signed
                    </Badge>
                  ) : r.status !== 'sent' ? (
                    <Badge color={STATUS[r.status]?.color} variant="light">
                      {STATUS[r.status]?.label}
                    </Badge>
                  ) : !turn ? (
                    <Badge color="gray" variant="light">
                      Waiting for others first
                    </Badge>
                  ) : null}
                  <Button
                    size="xs"
                    variant={turn ? 'filled' : 'default'}
                    onClick={() => setOpen(r.id)}
                    leftSection={turn ? <IconSignature {...ICON} /> : null}
                  >
                    {turn ? (r.me?.role === 'fill' ? 'Review and fill in' : 'Review and sign') : 'Open'}
                  </Button>
                </Group>
              </Group>
            </Paper>
          );
        })}
      </Stack>
      {open ? (
        <SignDocument
          id={open}
          onClose={() => setOpen(null)}
          onDone={async () => {
            setOpen(null);
            await q.reload();
          }}
        />
      ) : null}
    </Stack>
  );
}
