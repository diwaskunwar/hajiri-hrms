import { Alert, Badge, Button, Group, Modal, Paper, PasswordInput, Stack, Text, TextInput } from '@mantine/core';
import { IconCircleCheck } from '@tabler/icons-react';
import { useState } from 'react';
import { jobs } from '../../api/jobs';
import { useAuth } from '../../auth/AuthProvider';
import { EmptyState } from '../../components/EmptyState';
import { JdView } from '../../components/jobs/JdView';
import { fmtDate } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

/** The job description in force for the person's designation, and their acknowledgement of it. */
export default function MyJobPage() {
  const q = useQuery(() => jobs.myJd(), []);
  const [acking, setAcking] = useState(false);
  const jd = q.data?.jd;
  if (q.loading) return null;
  if (q.error) return <Alert color="red">{q.error}</Alert>;
  if (!jd) return <EmptyState title="No job description yet" hint="HR has not published a job description for your designation." />;
  const acked = q.data.acknowledgedAt;
  return (
    <Stack gap="md" maw={820}>
      {jd.requiresAck && !acked ? (
        <Alert color="yellow" variant="light" title="Please read and acknowledge your job description">
          <Group justify="space-between">
            <Text size="sm">Confirm that you have read version {jd.version} of the {jd.designation} job description.</Text>
            <Button size="xs" onClick={() => setAcking(true)}>
              Acknowledge
            </Button>
          </Group>
        </Alert>
      ) : null}
      {acked ? (
        <Group gap="xs">
          <IconCircleCheck size={18} color="var(--mantine-color-green-6)" />
          <Text size="sm">
            You acknowledged this version on {fmtDate(acked.slice(0, 10))} as “{q.data.typedName}”.
          </Text>
        </Group>
      ) : null}
      <Paper withBorder radius="md" p="lg">
        <Group justify="space-between" mb="sm">
          <Text size="sm" c="dimmed">
            {jd.designation}
          </Text>
          <Badge variant="light">version {jd.version}</Badge>
        </Group>
        <JdView jd={jd} />
      </Paper>
      {acking ? (
        <AckModal
          jd={jd}
          onClose={() => setAcking(false)}
          onDone={async () => {
            setAcking(false);
            await q.reload();
          }}
        />
      ) : null}
    </Stack>
  );
}

function AckModal({ jd, onClose, onDone }) {
  const { user } = useAuth();
  const [name, setName] = useState(user?.name && !user.name.includes('@') ? user.name : '');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    setBusy(true);
    try {
      await jobs.acknowledgeJd(jd.id, { typedName: name.trim(), password });
      toast.ok('Thank you. Your acknowledgement is recorded.');
      onDone();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title="Acknowledge job description" centered>
      <Stack>
        <Text size="sm">
          I have read the {jd.designation} job description (version {jd.version}) and understand my responsibilities.
        </Text>
        <TextInput label="Your full name" required value={name} onChange={(e) => setName(e.currentTarget.value)} maxLength={120} />
        <PasswordInput
          label="Your password"
          description="To confirm it is you"
          required
          value={password}
          onChange={(e) => setPassword(e.currentTarget.value)}
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={submit} loading={busy} disabled={!name.trim() || !password}>
            I acknowledge
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
