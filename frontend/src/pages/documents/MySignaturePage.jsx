import { Alert, Box, Button, Group, Modal, Paper, Stack, Text } from '@mantine/core';
import { IconSignature, IconTrash } from '@tabler/icons-react';
import { useState } from 'react';
import { nptDateOf } from '../../api/documents';
import { esign } from '../../api/esign';
import { useAuth } from '../../auth/AuthProvider';
import { ConfirmDialog } from '../../components/ConfirmDialog';
import { SectionTitle } from '../../components/PageHeader';
import { SignaturePad } from '../../components/esign/SignaturePad';
import { fmtDate } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

/** Set up my signature once (draw, type or upload a photo); documents then use it without asking each time. */
export default function MySignaturePage() {
  const { user } = useAuth();
  const q = useQuery(() => esign.mySignature(), []);
  const [editing, setEditing] = useState(false);
  const [removing, setRemoving] = useState(false);
  const saved = q.data?.signature;

  return (
    <Stack gap="md" maw={640}>
      <SectionTitle hint="Used for every document you sign in Hajiri. Signing still asks for your password each time.">
        My signature
      </SectionTitle>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      {saved ? (
        <Paper withBorder radius="md" p="md">
          <Stack gap="sm">
            <Box style={{ background: '#fff', border: '1px solid var(--mantine-color-gray-3)', borderRadius: 8, padding: 12 }}>
              <img
                src={saved}
                alt="Your saved signature"
                style={{ maxHeight: 110, maxWidth: '100%', display: 'block', margin: '0 auto' }}
              />
            </Box>
            <Group justify="space-between">
              <Text size="xs" c="dimmed">
                Last changed {fmtDate(nptDateOf(q.data.updatedAt))}
              </Text>
              <Group gap="xs">
                <Button variant="subtle" color="red" size="xs" leftSection={<IconTrash size={14} />} onClick={() => setRemoving(true)}>
                  Remove
                </Button>
                <Button size="xs" leftSection={<IconSignature size={14} />} onClick={() => setEditing(true)}>
                  Change
                </Button>
              </Group>
            </Group>
          </Stack>
        </Paper>
      ) : !q.loading ? (
        <Paper withBorder radius="md" p="lg">
          <Stack align="center" gap="sm">
            <IconSignature size={32} stroke={1.4} color="var(--hj-hydro)" />
            <Text fw={600}>No signature set up yet</Text>
            <Text size="sm" c="dimmed" ta="center">
              Draw it, type your name in a handwriting style, or upload a photo of your signature on white paper.
            </Text>
            <Button onClick={() => setEditing(true)} leftSection={<IconSignature size={16} />}>
              Set up my signature
            </Button>
          </Stack>
        </Paper>
      ) : null}

      <EditSignatureModal
        opened={editing}
        defaultName={user?.name ?? ''}
        onClose={() => setEditing(false)}
        onSaved={(r) => {
          q.setData(r);
          setEditing(false);
          toast.ok('Signature saved. It will be used when you sign documents.');
        }}
      />
      <ConfirmDialog
        opened={removing}
        title="Remove your saved signature?"
        message="You will be asked to adopt a signature the next time you sign a document."
        confirmLabel="Remove"
        onClose={() => setRemoving(false)}
        onConfirm={async () => {
          try {
            q.setData(await esign.deleteMySignature());
            toast.ok('Saved signature removed.');
          } catch (e) {
            toast.err(e);
          }
          setRemoving(false);
        }}
      />
    </Stack>
  );
}

export function EditSignatureModal({ opened, defaultName, onClose, onSaved }) {
  const [draft, setDraft] = useState(null);
  const [busy, setBusy] = useState(false);
  return (
    <Modal
      opened={opened}
      onClose={busy ? () => undefined : onClose}
      title={<Text fw={700}>Set up your signature</Text>}
      size="lg"
      centered
    >
      {opened ? (
        <Stack>
          <SignaturePad defaultName={defaultName} onChange={setDraft} />
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button
              disabled={!draft}
              loading={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  onSaved(await esign.saveMySignature(draft));
                } catch (e) {
                  toast.err(e);
                } finally {
                  setBusy(false);
                }
              }}
            >
              Save signature
            </Button>
          </Group>
        </Stack>
      ) : null}
    </Modal>
  );
}
