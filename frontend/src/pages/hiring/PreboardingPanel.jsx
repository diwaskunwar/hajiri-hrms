import { Alert, Anchor, Badge, Button, CopyButton, Group, Paper, SimpleGrid, Stack, Text, TextInput } from '@mantine/core';
import { IconCheck, IconCopy, IconLink, IconSend } from '@tabler/icons-react';
import { useState } from 'react';
import { hiring } from '../../api/hiring';
import { fmtDate } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

const STATUS = {
  sent: { label: 'Link sent', color: 'blue' },
  accepted: { label: 'Offer accepted', color: 'teal' },
  declined: { label: 'Offer declined', color: 'red' },
  submitted: { label: 'Details received', color: 'green' },
  revoked: { label: 'Revoked', color: 'gray' },
};

/** HR's view of a candidate's pre-boarding link: send it once the offer is approved, then see what they sent. */
export function PreboardingPanel({ appId, offer, onChanged }) {
  const q = useQuery(() => hiring.preboarding(appId), [appId]);
  const [link, setLink] = useState(null);
  const [busy, setBusy] = useState(null);
  const live = (q.data?.invites ?? []).find((i) => i.status !== 'revoked');
  const canSend = offer && ['approved', 'accepted'].includes(offer.status);

  const send = async () => {
    setBusy('send');
    try {
      const r = await hiring.sendPreboarding(offer.id);
      setLink(`${window.location.origin}${r.path}`);
      toast.ok('Link ready. Send it to the candidate by email or message.');
      await q.reload();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(null);
    }
  };
  const revoke = async () => {
    setBusy('revoke');
    try {
      await hiring.revokePreboarding(live.id);
      setLink(null);
      toast.ok('Link revoked.');
      await q.reload();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(null);
    }
  };

  if (!canSend && !live) return null;
  return (
    <Paper withBorder radius="md" p="sm">
      <Group justify="space-between" mb="xs">
        <Group gap="xs">
          <IconLink size={16} />
          <Text size="sm" fw={600}>
            Pre-boarding
          </Text>
          {live ? (
            <Badge size="sm" variant="light" color={STATUS[live.status].color}>
              {STATUS[live.status].label}
            </Badge>
          ) : null}
        </Group>
        <Group gap="xs">
          {canSend && !live?.appliedToEmployeeId ? (
            <Button size="xs" variant={live ? 'default' : 'filled'} leftSection={<IconSend size={14} />} loading={busy === 'send'} onClick={send}>
              {live ? 'New link' : 'Send pre-boarding link'}
            </Button>
          ) : null}
          {live && !live.appliedToEmployeeId ? (
            <Button size="xs" variant="subtle" color="red" loading={busy === 'revoke'} onClick={revoke}>
              Revoke
            </Button>
          ) : null}
        </Group>
      </Group>
      {!live && !link ? (
        <Text size="xs" c="dimmed">
          The candidate reads and signs the offer online, then sends their personal, bank and ID details and documents before day one.
          Everything goes on their employee record when you hire them.
        </Text>
      ) : null}
      {link ? (
        <Group gap="xs" wrap="nowrap" mb="xs">
          <TextInput size="xs" readOnly value={link} style={{ flex: 1 }} aria-label="Pre-boarding link" />
          <CopyButton value={link}>
            {({ copied, copy }) => (
              <Button size="xs" variant="light" onClick={copy} leftSection={copied ? <IconCheck size={14} /> : <IconCopy size={14} />}>
                {copied ? 'Copied' : 'Copy'}
              </Button>
            )}
          </CopyButton>
        </Group>
      ) : null}
      {link ? (
        <Text size="xs" c="dimmed" mb="xs">
          The link is shown only now. It works for 21 days; anyone with it can open the candidate&apos;s portal.
        </Text>
      ) : null}
      {live ? <InviteDetails invite={live} onChanged={onChanged} /> : null}
    </Paper>
  );
}

function InviteDetails({ invite }) {
  const d = invite.details;
  return (
    <Stack gap="xs">
      <Text size="xs" c="dimmed">
        {invite.openedAt ? `Opened ${fmtDate(invite.openedAt.slice(0, 10))}` : 'Not opened yet'}
        {invite.respondedAt && invite.acceptedName
          ? ` · signed as “${invite.acceptedName}” on ${fmtDate(invite.respondedAt.slice(0, 10))}`
          : ''}
        {invite.status === 'declined' ? ` · declined${invite.declineReason ? `: ${invite.declineReason}` : ''}` : ''}
        {invite.appliedToEmployeeId ? ' · applied to the employee record' : ''}
      </Text>
      {d ? (
        <SimpleGrid cols={{ base: 1, sm: 2 }} spacing={4}>
          <Field label="Date of birth" value={d.dob} />
          <Field label="Gender" value={d.gender} />
          <Field label="Personal phone" value={d.personalPhone} />
          <Field label="Personal email" value={d.personalEmail} />
          <Field label="PAN" value={d.pan} />
          <Field label="Citizenship no." value={d.citizenshipNo} />
          <Field label="Bank" value={d.bank ? [d.bank.bankName, d.bank.branch, d.bank.accountNo].filter(Boolean).join(' · ') : null} />
          <Field
            label="Emergency contact"
            value={d.emergencyContact ? `${d.emergencyContact.name} (${d.emergencyContact.relation ?? ''}) ${d.emergencyContact.phone}` : null}
          />
          <Field
            label="Permanent address"
            value={d.permanentAddress ? [d.permanentAddress.municipality, d.permanentAddress.ward && `ward ${d.permanentAddress.ward}`, d.permanentAddress.district].filter(Boolean).join(', ') : null}
          />
        </SimpleGrid>
      ) : invite.status === 'accepted' ? (
        <Alert variant="light" color="blue" p="xs">
          Offer accepted. Waiting for the candidate&apos;s details.
        </Alert>
      ) : null}
      {invite.files.length ? (
        <Group gap="xs">
          {invite.files.map((f) => (
            <Anchor key={f.id} size="xs" href={hiring.preboardingFileUrl(invite.id, f.fileId)} target="_blank" rel="noreferrer">
              {f.label}
            </Anchor>
          ))}
        </Group>
      ) : null}
    </Stack>
  );
}

function Field({ label, value }) {
  if (!value) return null;
  return (
    <Text size="xs">
      <Text span c="dimmed" size="xs">
        {label}:{' '}
      </Text>
      {value}
    </Text>
  );
}
