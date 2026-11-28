import { Badge, Button, Group, Modal, Paper, Select, Stack, Text, Textarea } from '@mantine/core';
import { IconArrowForwardUp, IconHourglassHigh } from '@tabler/icons-react';
import { useState } from 'react';
import { auth as authApi, workflow as wfApi } from '../api';
import { toast } from '../lib/toast';
import { useQuery } from '../lib/useQuery';

const waited = (h) => (h >= 48 ? `${Math.round(h / 24)} days` : `${h} hours`);

/**
 * For HR on Approvals: requests waiting two days or more, who they are waiting on, and "Move to…" to give the step
 * to someone else (another manager, a deputy, HR). The move is recorded on the request and in the audit log.
 */
export function StuckApprovals() {
  const q = useQuery(() => wfApi.stuck(48), []);
  const [moving, setMoving] = useState(null);
  const items = q.data?.items ?? [];
  if (!items.length) return null;
  return (
    <Paper withBorder p="md">
      <Group gap={8} mb="sm">
        <IconHourglassHigh size={18} color="var(--hj-warn)" />
        <Text fw={700}>Waiting too long</Text>
        <Badge color="orange" variant="light">
          {items.length}
        </Badge>
      </Group>
      <Text size="sm" c="dimmed" mb="sm">
        These requests have waited two days or more. Remind the person, or move the request to someone who can decide.
      </Text>
      <Stack gap={6}>
        {items.slice(0, 20).map((it) => (
          <Group key={it.instanceId} justify="space-between" wrap="nowrap" gap="sm" py={6} style={{ borderTop: '1px solid var(--hj-line-soft)' }}>
            <div style={{ minWidth: 0 }}>
              <Text size="sm" fw={600} truncate>
                {it.employee?.nameEn ?? 'Request'} · {it.summary?.title ?? it.objectType.replace(/_/g, ' ')}
              </Text>
              <Text size="xs" c="dimmed">
                Waiting {waited(it.waitingHours)} on {it.waitingOn.join(', ')} · step {it.step} of {it.totalSteps}
              </Text>
            </div>
            <Button size="xs" variant="light" leftSection={<IconArrowForwardUp size={14} />} onClick={() => setMoving(it)}>
              Move to…
            </Button>
          </Group>
        ))}
      </Stack>
      {moving ? (
        <MoveDialog
          item={moving}
          onClose={() => setMoving(null)}
          onDone={() => {
            setMoving(null);
            q.reload();
          }}
        />
      ) : null}
    </Paper>
  );
}

function MoveDialog({ item, onClose, onDone }) {
  const users = useQuery(() => authApi.users(), []);
  const [to, setTo] = useState(null);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const list = (users.data?.users ?? users.data ?? []).filter((u) => u.status !== 'disabled');
  const save = async () => {
    setBusy(true);
    try {
      const r = await wfApi.reassign(item.instanceId, to, reason.trim());
      toast.ok(`Moved to ${r.movedTo}. They have been told.`, 'Request moved');
      onDone();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title="Move this request">
      <Stack>
        <Text size="sm" c="dimmed">
          Only this request moves; the approval flow stays as it is. The new person can decide this step.
        </Text>
        <Select
          label="Move to"
          searchable
          data={list.map((u) => ({ value: u.id, label: `${u.name} (${u.email})` }))}
          value={to}
          onChange={setTo}
          nothingFoundMessage="Nobody matches"
        />
        <Textarea label="Why" placeholder="For example: manager on leave this week" value={reason} onChange={(e) => setReason(e.currentTarget.value)} autosize minRows={2} />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button loading={busy} disabled={!to || reason.trim().length < 3} onClick={() => void save()}>
            Move request
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
