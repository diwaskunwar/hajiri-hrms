import { Button, Group, Modal, Select, Stack, Text, Textarea } from '@mantine/core';
import { IconArrowForwardUp, IconCheck, IconHourglassHigh, IconX } from '@tabler/icons-react';
import { useState } from 'react';
import { auth as authApi, workflow as wfApi } from '../api';
import { toast } from '../lib/toast';
import { Section } from './Section';
import { useQuery } from '../lib/useQuery';

const KIND = {
  leave_request: 'Leave',
  regularisation_request: 'Attendance correction',
  ot_request: 'Overtime',
  timesheet: 'Timesheet',
  shift_swap: 'Shift swap',
};
const kindOf = (t) =>
  KIND[t] ??
  t
    .replace(/_request$/, '')
    .replace(/_/g, ' ')
    .replace(/^./, (c) => c.toUpperCase());

const waited = (h) => (h >= 48 ? `${Math.round(h / 24)} days` : `${h} hours`);

/**
 * For HR on Approvals: requests waiting two days or more, who they are waiting on, and "Move to…" to give the step
 * to someone else (another manager, a deputy, HR). The move is recorded on the request and in the audit log.
 */
/**
 * `mine`: ids already in the person's own list (left out here, so nothing shows twice). `kind`: the page's type
 * filter ('all' or an object type), applied here too.
 */
export function StuckApprovals({ onChanged, onDetails, renderSummary, mine, kind = 'all' }) {
  const q = useQuery(() => wfApi.stuck(48), []);
  const [moving, setMoving] = useState(null);
  const [rejecting, setRejecting] = useState(null);
  const [busy, setBusy] = useState(null);
  const all = q.data?.items ?? [];
  const items = all.filter((it) => !mine?.has(it.instanceId) && (kind === 'all' || it.objectType === kind));
  const approve = async (it) => {
    setBusy(it.instanceId);
    try {
      await wfApi.approve(it.instanceId);
      toast.ok(`${it.employee?.nameEn || 'The request'} approved.`, 'Approved');
      q.setData({ ...q.data, items: all.filter((x) => x.instanceId !== it.instanceId) });
      onChanged?.();
    } catch (e) {
      toast.err(e, 'Could not approve');
    } finally {
      setBusy(null);
    }
  };
  if (!items.length) return null;
  return (
    <Section
      id="approvals.stuck"
      title="Stuck with others"
      icon={<IconHourglassHigh size={18} stroke={1.6} color="var(--hj-warn)" />}
      count={items.length}
      countColor="orange"
      hint="Waiting two days or more on someone else. Remind them, decide it yourself, or move it to someone who can."
    >
      <Stack gap={0}>
        {items.slice(0, 20).map((it) => (
          <Group key={it.instanceId} justify="space-between" wrap="nowrap" gap="sm" py={6} className="hj-row-line">
            <div style={{ minWidth: 0 }}>
              <Text size="sm" fw={600} truncate>
                {it.employee?.nameEn || 'Someone'} · {kindOf(it.objectType)}
              </Text>
              {renderSummary ? <div className="hj-stuck-summary">{renderSummary(it)}</div> : null}
              <Text size="xs" c="dimmed">
                Waiting {waited(it.waitingHours)} on {it.waitingOn.join(', ')} · step {it.step} of {it.totalSteps}
              </Text>
            </div>
            <Group gap={6} wrap="nowrap" style={{ flex: 'none' }}>
              {onDetails ? (
                <Button size="xs" variant="subtle" color="gray" onClick={() => onDetails(it)}>
                  Details
                </Button>
              ) : null}
              <Button
                size="xs"
                variant="subtle"
                color="gray"
                leftSection={<IconArrowForwardUp size={14} stroke={1.6} />}
                onClick={() => setMoving(it)}
              >
                Move to…
              </Button>
              {it.canDecide ? (
                <>
                  <Button
                    size="xs"
                    variant="default"
                    leftSection={<IconX size={14} stroke={1.6} />}
                    disabled={busy === it.instanceId}
                    onClick={() => setRejecting(it)}
                  >
                    Reject
                  </Button>
                  <Button
                    size="xs"
                    leftSection={<IconCheck size={14} stroke={1.8} />}
                    loading={busy === it.instanceId}
                    onClick={() => void approve(it)}
                  >
                    Approve
                  </Button>
                </>
              ) : null}
            </Group>
          </Group>
        ))}
      </Stack>
      {rejecting ? (
        <RejectDialog
          item={rejecting}
          onClose={() => setRejecting(null)}
          onDone={() => {
            q.setData({ ...q.data, items: all.filter((x) => x.instanceId !== rejecting.instanceId) });
            setRejecting(null);
            onChanged?.();
          }}
        />
      ) : null}
      {moving ? (
        <MoveDialog
          item={moving}
          onClose={() => setMoving(null)}
          onDone={() => {
            setMoving(null);
            q.reload();
            onChanged?.();
          }}
        />
      ) : null}
    </Section>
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
        <Textarea
          label="Why"
          placeholder="For example: manager on leave this week"
          value={reason}
          onChange={(e) => setReason(e.currentTarget.value)}
          autosize
          minRows={2}
        />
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

function RejectDialog({ item, onClose, onDone }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      await wfApi.reject(item.instanceId, reason.trim());
      toast.ok(`${item.employee?.nameEn || 'They'} will see your reason.`, 'Rejected');
      onDone();
    } catch (e) {
      toast.err(e, 'Could not reject');
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title="Reject request" centered>
      <Stack>
        <Textarea
          label="Reason"
          description="At least 3 characters. The employee sees this."
          value={reason}
          onChange={(e) => setReason(e.currentTarget.value)}
          autosize
          minRows={2}
          data-autofocus
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button color="red" loading={busy} disabled={reason.trim().length < 3} onClick={() => void save()}>
            Reject request
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
