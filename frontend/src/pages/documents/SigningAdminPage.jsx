import {
  Alert,
  Badge,
  Button,
  Divider,
  Drawer,
  Group,
  Modal,
  Paper,
  Progress,
  ScrollArea,
  SegmentedControl,
  Stack,
  Table,
  Text,
  Textarea,
  Timeline,
} from '@mantine/core';
import {
  IconBell,
  IconCircleCheck,
  IconDownload,
  IconFileText,
  IconLink,
  IconPaperclip,
  IconRepeat,
  IconSend,
  IconShieldCheck,
  IconSignature,
  IconX,
} from '@tabler/icons-react';
import { useState } from 'react';
import { esign, SIGNER_STATUS, STATUS } from '../../api/esign';
import { nptDateOf } from '../../api/documents';
import { EmptyState } from '../../components/EmptyState';
import { SectionTitle } from '../../components/PageHeader';
import { SendWizard } from '../../components/esign/SendWizard';
import { fmtDate, fmtTime } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';
import { PageToolbar } from '../../components/PageToolbar';

const ICON = { size: 16, stroke: 1.6 };

const when = (ts) => (ts ? `${fmtDate(nptDateOf(ts))} ${fmtTime(ts)}` : '—');

/** HR: documents sent to employees for signing. */
export default function SigningAdminPage() {
  const [status, setStatus] = useState('');
  const q = useQuery(() => esign.list(status ? { status } : {}), [status]);
  const [editing, setEditing] = useState(null); // {} for new, or a draft request
  const [openId, setOpenId] = useState(null);
  const [openBatch, setOpenBatch] = useState(null);
  // Copies sent to many employees at once show as one row per batch.
  const rows = [];
  const batches = {};
  for (const r of q.data?.requests ?? []) {
    if (!r.batchId) {
      rows.push(r);
      continue;
    }
    if (!batches[r.batchId]) {
      batches[r.batchId] = { batch: true, id: r.batchId, title: r.title, copies: [], sentAt: r.sentAt };
      rows.push(batches[r.batchId]);
    }
    batches[r.batchId].copies.push(r);
  }
  const list = rows;

  return (
    <Stack gap="md">
      <SectionTitle
        hint="Send a PDF to one or more employees. Each signs in Hajiri; the signed PDF carries a digital signature per signer and an audit-trail page."
        actions={
          <Button leftSection={<IconSignature {...ICON} />} onClick={() => setEditing({})}>
            Send a document
          </Button>
        }
      >
        Documents for signing
      </SectionTitle>
      <PageToolbar>
        <SegmentedControl
          size="xs"
          value={status}
          onChange={setStatus}
          data={[
            { value: '', label: 'All' },
            { value: 'draft', label: 'Drafts' },
            { value: 'sent', label: 'Out for signing' },
            { value: 'completed', label: 'Completed' },
            { value: 'declined', label: 'Declined' },
            { value: 'voided', label: 'Voided' },
          ]}
        />
      </PageToolbar>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      {!q.loading && !list.length ? (
        <EmptyState
          icon={<IconFileText size={28} stroke={1.4} />}
          title="No documents yet"
          hint="Upload an offer letter, contract or policy and choose who signs it."
        />
      ) : (
        <Paper withBorder radius="md">
          <ScrollArea>
            <Table highlightOnHover verticalSpacing="sm" miw={640}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Document</Table.Th>
                  <Table.Th>Status</Table.Th>
                  <Table.Th>Signed</Table.Th>
                  <Table.Th>Sent</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {list.map((r) =>
                  r.batch ? (
                    <BatchRow key={r.id} b={r} onOpen={() => setOpenBatch(r.id)} />
                  ) : (
                    <Table.Tr key={r.id} style={{ cursor: 'pointer' }} onClick={() => setOpenId(r.id)}>
                      <Table.Td>
                        <Text size="sm" fw={600}>
                          {r.title}
                        </Text>
                        <Text size="xs" c="dimmed" lineClamp={1}>
                          {r.signers.map((s) => s.name).join(', ')}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <Badge variant="light" color={STATUS[r.status]?.color}>
                          {STATUS[r.status]?.label ?? r.status}
                        </Badge>
                      </Table.Td>
                      <Table.Td w={160}>
                        <Group gap={8} wrap="nowrap">
                          <Progress value={r.total ? (100 * r.signed) / r.total : 0} w={70} size="sm" color="green" />
                          <Text size="xs" c="dimmed">
                            {r.signed}/{r.total}
                          </Text>
                        </Group>
                      </Table.Td>
                      <Table.Td>
                        <Text size="xs">{r.sentAt ? fmtDate(nptDateOf(r.sentAt)) : '—'}</Text>
                      </Table.Td>
                    </Table.Tr>
                  ),
                )}
              </Table.Tbody>
            </Table>
          </ScrollArea>
        </Paper>
      )}
      {editing ? (
        <SendWizard
          draft={editing.id ? editing : null}
          startStep={editing.again ? 2 : 0}
          onClose={() => setEditing(null)}
          onSaved={async (r) => {
            setEditing(null);
            await q.reload();
            if (r.batchId && !r.id) setOpenBatch(r.batchId);
            else setOpenId(r.id);
          }}
        />
      ) : null}
      <BatchDrawer batchId={openBatch} onClose={() => setOpenBatch(null)} onOpenCopy={(id) => setOpenId(id)} onChanged={q.reload} />
      <RequestDrawer
        id={openId}
        onClose={() => setOpenId(null)}
        onChanged={q.reload}
        onEdit={(r, again = false) => {
          setOpenId(null);
          setEditing({ ...r, again });
        }}
      />
    </Stack>
  );
}

/** One request: progress, signers, actions, verification and the audit trail. */
function RequestDrawer({ id, onClose, onChanged, onEdit }) {
  const q = useQuery(() => (id ? esign.get(id) : Promise.resolve(null)), [id]);
  const ev = useQuery(() => (id ? esign.events(id) : Promise.resolve(null)), [id]);
  const [verify, setVerify] = useState(null);
  const [voiding, setVoiding] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(null);
  const r = q.data?.request;

  const act = async (name, fn, ok) => {
    setBusy(name);
    try {
      await fn();
      if (ok) toast.ok(ok);
      await Promise.all([q.reload(), ev.reload(), onChanged()]);
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(null);
    }
  };

  return (
    <Drawer
      opened={!!id}
      onClose={() => {
        setVerify(null);
        onClose();
      }}
      position="right"
      size="lg"
      title={<Text fw={700}>{r?.title ?? 'Document'}</Text>}
    >
      {r ? (
        <Stack gap="md">
          <Group gap="xs">
            <Badge variant="light" color={STATUS[r.status]?.color}>
              {STATUS[r.status]?.label}
            </Badge>
            <Text size="sm" c="dimmed">
              {r.signed} of {r.total} signed · {r.sequential ? 'in order' : 'any order'}
              {r.dueOn ? ` · due ${fmtDate(r.dueOn)}` : ''}
            </Text>
          </Group>
          {r.message ? (
            <Text size="sm" style={{ whiteSpace: 'pre-wrap' }}>
              {r.message}
            </Text>
          ) : null}
          {r.voidReason ? <Alert color="gray">Voided: {r.voidReason}</Alert> : null}

          <Group gap="xs">
            <Button
              component="a"
              href={esign.originalUrl(r.id)}
              target="_blank"
              rel="noopener"
              variant="default"
              size="xs"
              leftSection={<IconFileText {...ICON} />}
            >
              Original
            </Button>
            {r.status === 'completed' ? (
              <Button component="a" href={esign.signedUrl(r.id, true)} size="xs" leftSection={<IconDownload {...ICON} />}>
                Signed PDF
              </Button>
            ) : null}
            {r.status === 'draft' ? (
              <>
                <Button size="xs" variant="default" onClick={() => onEdit(r)}>
                  Edit
                </Button>
                <Button
                  size="xs"
                  leftSection={<IconSend {...ICON} />}
                  loading={busy === 'send'}
                  onClick={() => act('send', () => esign.send(r.id), 'Sent for signing.')}
                >
                  Send
                </Button>
              </>
            ) : null}
            {r.status === 'sent' ? (
              <Button
                size="xs"
                variant="default"
                leftSection={<IconLink {...ICON} />}
                onClick={() =>
                  navigator.clipboard
                    .writeText(`${window.location.origin}/me/profile/sign?doc=${r.id}`)
                    .then(() => toast.ok('Signing link copied. Signers open it after signing in.'))
                    .catch(() => toast.err(new Error('Could not copy the link.')))
                }
              >
                Copy signing link
              </Button>
            ) : null}
            {r.status === 'sent' ? (
              <Button
                size="xs"
                variant="default"
                leftSection={<IconBell {...ICON} />}
                loading={busy === 'remind'}
                onClick={() => act('remind', () => esign.remind(r.id), 'Reminder sent.')}
              >
                Remind
              </Button>
            ) : null}
            {r.status === 'draft' || r.status === 'sent' ? (
              <Button size="xs" variant="subtle" color="red" leftSection={<IconX {...ICON} />} onClick={() => setVoiding(true)}>
                Void
              </Button>
            ) : null}
            {['completed', 'declined', 'voided'].includes(r.status) ? (
              <Button
                size="xs"
                variant="default"
                leftSection={<IconRepeat {...ICON} />}
                loading={busy === 'again'}
                onClick={async () => {
                  setBusy('again');
                  try {
                    const res = await esign.sendAgain(r.id);
                    toast.ok(
                      'A new draft with the same PDF, people and fields. Check it and send.' +
                        (res.skipped.length ? ` Left out: ${res.skipped.join('; ')}` : ''),
                    );
                    await onChanged();
                    onEdit(res.request, true);
                  } catch (e) {
                    toast.err(e);
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                Send again
              </Button>
            ) : null}
            {r.status === 'completed' ? (
              <Button
                size="xs"
                variant="subtle"
                leftSection={<IconShieldCheck {...ICON} />}
                loading={busy === 'verify'}
                onClick={async () => {
                  setBusy('verify');
                  try {
                    setVerify(await esign.verify(r.id));
                  } catch (e) {
                    toast.err(e);
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                Verify
              </Button>
            ) : null}
          </Group>

          {verify ? <VerifyResult v={verify} /> : null}

          <Divider label="Signers" labelPosition="left" />
          <Stack gap={6}>
            {r.signers.map((s, i) => (
              <Paper key={s.id} withBorder p="xs" radius="md">
                <Group justify="space-between" wrap="nowrap">
                  <div style={{ minWidth: 0 }}>
                    <Text size="sm" fw={600}>
                      {r.sequential ? `${i + 1}. ` : ''}
                      {s.name}
                    </Text>
                    <Text size="xs" c="dimmed">
                      {s.signedAt ? `Signed ${when(s.signedAt)}` : s.viewedAt ? `Opened ${when(s.viewedAt)}` : 'Not opened yet'}
                      {s.declineReason ? ` · "${s.declineReason}"` : ''}
                    </Text>
                  </div>
                  <Group gap={4} wrap="nowrap">
                    {s.role && s.role !== 'sign' ? (
                      <Badge variant="outline" color="gray">
                        {s.role === 'fill' ? 'Fills in' : 'Gets a copy'}
                      </Badge>
                    ) : null}
                    {s.role !== 'view' ? (
                      <Badge variant="light" color={SIGNER_STATUS[s.status]?.color}>
                        {s.myTurn ? 'Their turn' : SIGNER_STATUS[s.status]?.label}
                      </Badge>
                    ) : null}
                  </Group>
                </Group>
                {(s.fieldValues ?? []).some((v) => v && typeof v === 'object' && v.file) ? (
                  <Group gap={6} mt={6}>
                    {(s.fieldValues ?? []).map((v, idx) =>
                      v && typeof v === 'object' && v.file ? (
                        <Button
                          key={idx}
                          component="a"
                          href={esign.attachmentUrl(r.id, s.id, idx)}
                          target="_blank"
                          rel="noopener"
                          size="compact-xs"
                          variant="light"
                          leftSection={<IconPaperclip size={12} />}
                        >
                          {(s.placements?.[idx]?.label ? `${s.placements[idx].label}: ` : '') + v.name}
                        </Button>
                      ) : null,
                    )}
                  </Group>
                ) : null}
              </Paper>
            ))}
          </Stack>

          <Divider label="Audit trail" labelPosition="left" />
          <Timeline bulletSize={14} lineWidth={2}>
            {(ev.data?.events ?? []).map((e, i) => (
              <Timeline.Item key={i} title={<Text size="sm">{eventText(e)}</Text>}>
                <Text size="xs" c="dimmed">
                  {when(e.at)}
                  {e.ip ? ` · ${e.ip}` : ''}
                </Text>
              </Timeline.Item>
            ))}
          </Timeline>
        </Stack>
      ) : null}

      <Modal opened={voiding} onClose={() => setVoiding(false)} title="Void this document?" centered>
        <Stack>
          <Text size="sm">Signers can no longer sign it. Signatures already given stay on record.</Text>
          <Textarea label="Reason" required value={reason} onChange={(e) => setReason(e.currentTarget.value)} maxLength={500} />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setVoiding(false)}>
              Cancel
            </Button>
            <Button
              color="red"
              disabled={!reason.trim()}
              loading={busy === 'void'}
              onClick={() =>
                act('void', () => esign.void(r.id, reason.trim()), 'Voided.').then(() => {
                  setVoiding(false);
                  setReason('');
                })
              }
            >
              Void
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Drawer>
  );
}

function eventText(e) {
  const who = e.signer || e.actor || 'Hajiri';
  switch (e.kind) {
    case 'created':
      return `${who} created the request`;
    case 'updated':
      return e.detail?.copiedFrom ? `${who} made this copy to be signed again` : `${who} edited the draft`;
    case 'sent':
      return `${who} sent it for signing`;
    case 'viewed':
      return `${who} opened it`;
    case 'signed':
      return `${who} signed`;
    case 'declined':
      return `${who} declined${e.detail?.reason ? `: "${e.detail.reason}"` : ''}`;
    case 'reminded':
      return `${who} sent a reminder`;
    case 'voided':
      return `${who} voided it${e.detail?.reason ? `: "${e.detail.reason}"` : ''}`;
    case 'completed':
      return 'Everyone signed; the signed PDF was created';
    default:
      return e.kind;
  }
}

function VerifyResult({ v }) {
  const ok =
    v.signedSha256Matches &&
    v.originalPreserved &&
    (v.pdfSignatures ?? []).every((s) => s.intact) &&
    v.signers.every((s) => s.approval === 'valid');
  return (
    <Alert
      color={ok ? 'green' : 'red'}
      icon={ok ? <IconCircleCheck size={18} /> : <IconX size={18} />}
      title={ok ? 'All checks passed' : 'A check failed'}
    >
      <Stack gap={2}>
        <Text size="xs">Stored signed PDF unchanged: {v.signedSha256Matches ? 'yes' : 'NO'}</Text>
        <Text size="xs">Original document preserved inside it: {v.originalPreserved ? 'yes' : 'NO'}</Text>
        {(v.pdfSignatures ?? []).map((s) => (
          <Text size="xs" key={s.field}>
            PDF signature {s.field}: {s.intact ? 'intact' : 'BROKEN'}
          </Text>
        ))}
        {v.signers.map((s) => (
          <Text size="xs" key={s.name}>
            {s.name}: approval signature {s.approval}
          </Text>
        ))}
        {v.certificate ? (
          <Text size="xs" c="dimmed">
            Certificate: {v.certificate.subject} ({v.certificate.source === 'derived' ? 'Hajiri self-signed' : 'configured certificate'})
          </Text>
        ) : null}
      </Stack>
    </Alert>
  );
}

function BatchRow({ b, onOpen }) {
  const done = b.copies.filter((c) => c.status === 'completed').length;
  const open = b.copies.filter((c) => c.status === 'sent').length;
  return (
    <Table.Tr style={{ cursor: 'pointer' }} onClick={onOpen}>
      <Table.Td>
        <Group gap={6} wrap="nowrap">
          <Text size="sm" fw={600}>
            {b.title}
          </Text>
          <Badge size="xs" variant="outline" color="grape">
            {b.copies.length} employees
          </Badge>
        </Group>
        <Text size="xs" c="dimmed">
          Each signs their own copy
        </Text>
      </Table.Td>
      <Table.Td>
        <Badge variant="light" color={open ? 'blue' : done === b.copies.length ? 'green' : 'gray'}>
          {open ? `${open} out for signing` : done === b.copies.length ? 'Completed' : 'Closed'}
        </Badge>
      </Table.Td>
      <Table.Td w={160}>
        <Group gap={8} wrap="nowrap">
          <Progress value={(100 * done) / b.copies.length} w={70} size="sm" color="green" />
          <Text size="xs" c="dimmed">
            {done}/{b.copies.length}
          </Text>
        </Group>
      </Table.Td>
      <Table.Td>
        <Text size="xs">{b.sentAt ? fmtDate(nptDateOf(b.sentAt)) : '—'}</Text>
      </Table.Td>
    </Table.Tr>
  );
}

/** The copies of one bulk send: who has signed, and reminders or voiding for all of them at once. */
function BatchDrawer({ batchId, onClose, onOpenCopy, onChanged }) {
  const q = useQuery(() => (batchId ? esign.batch(batchId) : Promise.resolve(null)), [batchId]);
  const [busy, setBusy] = useState(null);
  const [voiding, setVoiding] = useState(false);
  const [reason, setReason] = useState('');
  const copies = q.data?.requests ?? [];
  const count = (st) => copies.filter((c) => c.status === st).length;

  const act = async (name, fn, ok) => {
    setBusy(name);
    try {
      const r = await fn();
      toast.ok(ok(r));
      await Promise.all([q.reload(), onChanged()]);
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(null);
    }
  };

  return (
    <Drawer opened={!!batchId} onClose={onClose} position="right" size="lg" title={<Text fw={700}>{copies[0]?.title ?? 'Batch'}</Text>}>
      <Stack gap="md">
        <Group gap="xs">
          <Badge color="green" variant="light">
            {count('completed')} completed
          </Badge>
          <Badge color="blue" variant="light">
            {count('sent')} waiting
          </Badge>
          {count('draft') ? (
            <Badge color="gray" variant="light">
              {count('draft')} drafts
            </Badge>
          ) : null}
          {count('declined') ? (
            <Badge color="red" variant="light">
              {count('declined')} declined
            </Badge>
          ) : null}
          {count('voided') ? (
            <Badge color="gray" variant="light">
              {count('voided')} voided
            </Badge>
          ) : null}
        </Group>
        <Group gap="xs">
          {count('draft') ? (
            <Button
              size="xs"
              leftSection={<IconSend {...ICON} />}
              loading={busy === 'send'}
              onClick={() =>
                act(
                  'send',
                  () => esign.sendBatch(batchId),
                  (r) => `${r.sent} sent.`,
                )
              }
            >
              Send drafts
            </Button>
          ) : null}
          {count('sent') ? (
            <Button
              size="xs"
              variant="default"
              leftSection={<IconBell {...ICON} />}
              loading={busy === 'remind'}
              onClick={() =>
                act(
                  'remind',
                  () => esign.remindBatch(batchId),
                  (r) => `${r.reminded} reminded.`,
                )
              }
            >
              Remind everyone waiting
            </Button>
          ) : null}
          {count('sent') || count('draft') ? (
            <Button size="xs" variant="subtle" color="red" leftSection={<IconX {...ICON} />} onClick={() => setVoiding(true)}>
              Void open copies
            </Button>
          ) : null}
        </Group>
        <Stack gap={6}>
          {copies.map((c) => {
            const emp = c.signers[0];
            return (
              <Paper key={c.id} withBorder p="xs" radius="md" style={{ cursor: 'pointer' }} onClick={() => onOpenCopy(c.id)}>
                <Group justify="space-between" wrap="nowrap">
                  <div>
                    <Text size="sm" fw={600}>
                      {emp?.name}
                    </Text>
                    <Text size="xs" c="dimmed">
                      {c.signers.map((s) => `${s.name}: ${SIGNER_STATUS[s.status]?.label}`).join(' · ')}
                    </Text>
                  </div>
                  <Badge variant="light" color={STATUS[c.status]?.color}>
                    {STATUS[c.status]?.label}
                  </Badge>
                </Group>
              </Paper>
            );
          })}
        </Stack>
      </Stack>
      <Modal opened={voiding} onClose={() => setVoiding(false)} title="Void all open copies?" centered>
        <Stack>
          <Text size="sm">Copies already signed or declined stay as they are.</Text>
          <Textarea label="Reason" required value={reason} onChange={(e) => setReason(e.currentTarget.value)} maxLength={500} />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setVoiding(false)}>
              Cancel
            </Button>
            <Button
              color="red"
              disabled={!reason.trim()}
              loading={busy === 'void'}
              onClick={() =>
                act(
                  'void',
                  () => esign.voidBatch(batchId, reason.trim()),
                  (r) => `${r.voided} voided.`,
                ).then(() => setVoiding(false))
              }
            >
              Void
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Drawer>
  );
}
