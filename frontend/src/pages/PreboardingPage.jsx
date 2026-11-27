import '@fontsource/dancing-script/400.css';
import {
  Alert,
  Badge,
  Box,
  Button,
  Center,
  Container,
  Divider,
  FileButton,
  Group,
  Loader,
  Paper,
  Select,
  SimpleGrid,
  Stack,
  Stepper,
  Text,
  Textarea,
  TextInput,
  Title,
} from '@mantine/core';
import { IconCircleCheck, IconTrash, IconUpload } from '@tabler/icons-react';
import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { fileToDataUrl } from '../api/files';
import { preboarding } from '../api/preboarding';
import { APP_NAME } from '../brand';
import { fmtDate } from '../lib/format';
import { toast } from '../lib/toast';

/** The candidate's pre-boarding portal (no sign-in): read and sign the offer, then send details and documents. */
export default function PreboardingPage() {
  const { token } = useParams();
  const [d, setD] = useState(null);
  const [error, setError] = useState(null);
  const load = async () => {
    try {
      setD(await preboarding.portal(token));
    } catch (e) {
      setError(e.message ?? String(e));
    }
  };
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);

  if (error)
    return (
      <Shell>
        <Alert color="red" title="This link does not work">
          {error}
        </Alert>
      </Shell>
    );
  if (!d)
    return (
      <Shell>
        <Center py="xl">
          <Loader />
        </Center>
      </Shell>
    );
  const step = d.status === 'sent' ? 0 : d.status === 'declined' ? 0 : d.status === 'accepted' ? 1 : 2;
  return (
    <Shell company={d.company}>
      <Stack gap="lg">
        <div>
          <Title order={2}>Welcome, {d.candidate.split(' ')[0]}</Title>
          <Text c="dimmed">
            {d.offer.designation} · joining {fmtDate(d.offer.joinDate)}
          </Text>
        </div>
        <Stepper active={step} size="sm">
          <Stepper.Step label="Your offer" description="Read and sign" />
          <Stepper.Step label="Your details" description="For your employee record" />
          <Stepper.Step label="Done" description="See you on day one" />
        </Stepper>
        {d.status === 'declined' ? (
          <Alert color="gray">You declined this offer. Thank you for letting us know.</Alert>
        ) : d.status === 'sent' ? (
          <OfferStep d={d} token={token} onDone={setD} />
        ) : (
          <>
            {d.status === 'submitted' ? (
              <Alert color="green" icon={<IconCircleCheck />} title="Thank you, we have your details">
                HR will check them. You can still correct anything below until you join.
              </Alert>
            ) : null}
            <DetailsStep d={d} token={token} onDone={setD} />
            <DocumentsStep d={d} token={token} onDone={setD} />
          </>
        )}
      </Stack>
    </Shell>
  );
}

function Shell({ company, children }) {
  return (
    <Box bg="var(--mantine-color-body)" mih="100vh" py="xl">
      <Container size="md">
        <Group justify="space-between" mb="lg">
          <Text fw={700}>{company ?? APP_NAME}</Text>
          <Badge variant="light">Pre-boarding</Badge>
        </Group>
        {children}
      </Container>
    </Box>
  );
}

function OfferStep({ d, token, onDone }) {
  const [name, setName] = useState('');
  const [declining, setDeclining] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const respond = async (body) => {
    setBusy(true);
    try {
      onDone(await preboarding.respond(token, body));
      toast.ok(body.response === 'accept' ? 'Offer accepted. Welcome aboard!' : 'Your answer is recorded.');
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Stack>
      <Paper withBorder radius="md" style={{ overflow: 'hidden' }}>
        <iframe title="Offer letter" srcDoc={d.letterHtml} sandbox="" style={{ width: '100%', height: 640, border: 0, background: '#fff' }} />
      </Paper>
      <Paper withBorder radius="md" p="md">
        <Stack>
          <Text fw={600}>Sign your offer</Text>
          <Text size="sm" c="dimmed">
            Type your full name exactly as it appears on the letter ({d.candidate}). Typing it and pressing Accept is your electronic
            signature: we record the time, your network address and a fingerprint of the letter above.
          </Text>
          <TextInput label="Your full name" value={name} onChange={(e) => setName(e.currentTarget.value)} maxLength={120} />
          {name ? (
            <Text style={{ fontFamily: '"Dancing Script", cursive', fontSize: 30 }} c="dark">
              {name}
            </Text>
          ) : null}
          <Group justify="space-between">
            <Button variant="subtle" color="gray" onClick={() => setDeclining((x) => !x)}>
              I want to decline
            </Button>
            <Button onClick={() => respond({ response: 'accept', typedName: name })} loading={busy} disabled={!name.trim()}>
              Accept and sign
            </Button>
          </Group>
          {declining ? (
            <Stack gap="xs">
              <Textarea label="Reason (optional)" value={reason} onChange={(e) => setReason(e.currentTarget.value)} maxLength={500} />
              <Button color="red" variant="light" loading={busy} onClick={() => respond({ response: 'decline', reason })} style={{ alignSelf: 'flex-end' }}>
                Decline the offer
              </Button>
            </Stack>
          ) : null}
        </Stack>
      </Paper>
    </Stack>
  );
}

const blank = (v) => (v === undefined || v === null ? '' : v);

function DetailsStep({ d, token, onDone }) {
  const init = d.details ?? {};
  const [f, setF] = useState({
    dob: blank(init.dob),
    gender: init.gender ?? null,
    maritalStatus: init.maritalStatus ?? null,
    bloodGroup: init.bloodGroup ?? null,
    personalEmail: blank(init.personalEmail),
    personalPhone: blank(init.personalPhone),
    pan: blank(init.pan),
    citizenshipNo: blank(init.citizenshipNo),
    citizenshipDistrict: blank(init.citizenshipDistrict),
    address: { district: '', municipality: '', ward: '', street: '', ...(init.permanentAddress ?? {}) },
    bank: { bankName: '', branch: '', accountName: '', accountNo: '', ...(init.bank ?? {}) },
    ec: { name: '', relation: '', phone: '', ...(init.emergencyContact ?? {}) },
  });
  const [busy, setBusy] = useState(false);
  const set = (k, v) => setF((x) => ({ ...x, [k]: v }));
  const nest = (k, sub, v) => setF((x) => ({ ...x, [k]: { ...x[k], [sub]: v } }));
  const save = async () => {
    setBusy(true);
    try {
      const body = {
        dob: f.dob || null,
        gender: f.gender,
        maritalStatus: f.maritalStatus,
        bloodGroup: f.bloodGroup,
        personalEmail: f.personalEmail || null,
        personalPhone: f.personalPhone || null,
        pan: f.pan || null,
        citizenshipNo: f.citizenshipNo || null,
        citizenshipDistrict: f.citizenshipDistrict || null,
        permanentAddress: {
          district: f.address.district || null,
          municipality: f.address.municipality || null,
          ward: f.address.ward ? Number(f.address.ward) : null,
          street: f.address.street || null,
        },
        bank: f.bank.accountNo
          ? { bankName: f.bank.bankName || null, branch: f.bank.branch || null, accountName: f.bank.accountName || null, accountNo: f.bank.accountNo }
          : null,
        emergencyContact: f.ec.name && f.ec.phone ? { name: f.ec.name, relation: f.ec.relation || null, phone: f.ec.phone } : null,
      };
      onDone(await preboarding.saveDetails(token, body));
      toast.ok('Saved. Thank you!');
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Paper withBorder radius="md" p="md">
      <Stack>
        <Text fw={600}>Your details</Text>
        <Text size="sm" c="dimmed">
          These go on your employee record so your first salary, SSF and tax are right. They are stored encrypted.
        </Text>
        <SimpleGrid cols={{ base: 1, sm: 2 }}>
          <TextInput label="Date of birth (AD)" type="date" value={f.dob} onChange={(e) => set('dob', e.currentTarget.value)} />
          <Select
            label="Gender"
            data={[
              { value: 'female', label: 'Female' },
              { value: 'male', label: 'Male' },
              { value: 'other', label: 'Other' },
            ]}
            value={f.gender}
            onChange={(v) => set('gender', v)}
          />
          <Select
            label="Marital status"
            data={[
              { value: 'single', label: 'Single' },
              { value: 'couple', label: 'Married' },
            ]}
            value={f.maritalStatus}
            onChange={(v) => set('maritalStatus', v)}
          />
          <Select
            label="Blood group"
            data={['A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-']}
            value={f.bloodGroup}
            onChange={(v) => set('bloodGroup', v)}
          />
          <TextInput label="Personal email" value={f.personalEmail} onChange={(e) => set('personalEmail', e.currentTarget.value)} />
          <TextInput label="Personal phone" value={f.personalPhone} onChange={(e) => set('personalPhone', e.currentTarget.value)} />
        </SimpleGrid>
        <Divider label="Identity" labelPosition="left" />
        <SimpleGrid cols={{ base: 1, sm: 3 }}>
          <TextInput label="PAN" description="9 digits" value={f.pan} onChange={(e) => set('pan', e.currentTarget.value.replace(/\D/g, ''))} maxLength={9} />
          <TextInput label="Citizenship number" value={f.citizenshipNo} onChange={(e) => set('citizenshipNo', e.currentTarget.value)} />
          <TextInput label="Issued in district" value={f.citizenshipDistrict} onChange={(e) => set('citizenshipDistrict', e.currentTarget.value)} />
        </SimpleGrid>
        <Divider label="Permanent address" labelPosition="left" />
        <SimpleGrid cols={{ base: 1, sm: 4 }}>
          <TextInput label="District" value={f.address.district} onChange={(e) => nest('address', 'district', e.currentTarget.value)} />
          <TextInput label="Municipality" value={f.address.municipality} onChange={(e) => nest('address', 'municipality', e.currentTarget.value)} />
          <TextInput label="Ward" value={f.address.ward} onChange={(e) => nest('address', 'ward', e.currentTarget.value.replace(/\D/g, ''))} maxLength={2} />
          <TextInput label="Street / tole" value={f.address.street} onChange={(e) => nest('address', 'street', e.currentTarget.value)} />
        </SimpleGrid>
        <Divider label="Salary account" labelPosition="left" />
        <SimpleGrid cols={{ base: 1, sm: 2 }}>
          <TextInput label="Bank" value={f.bank.bankName} onChange={(e) => nest('bank', 'bankName', e.currentTarget.value)} />
          <TextInput label="Branch" value={f.bank.branch} onChange={(e) => nest('bank', 'branch', e.currentTarget.value)} />
          <TextInput label="Account name" value={f.bank.accountName} onChange={(e) => nest('bank', 'accountName', e.currentTarget.value)} />
          <TextInput label="Account number" value={f.bank.accountNo} onChange={(e) => nest('bank', 'accountNo', e.currentTarget.value.trim())} />
        </SimpleGrid>
        <Divider label="Emergency contact" labelPosition="left" />
        <SimpleGrid cols={{ base: 1, sm: 3 }}>
          <TextInput label="Name" value={f.ec.name} onChange={(e) => nest('ec', 'name', e.currentTarget.value)} />
          <TextInput label="Relation" value={f.ec.relation} onChange={(e) => nest('ec', 'relation', e.currentTarget.value)} />
          <TextInput label="Phone" value={f.ec.phone} onChange={(e) => nest('ec', 'phone', e.currentTarget.value)} />
        </SimpleGrid>
        <Group justify="flex-end">
          <Button onClick={save} loading={busy}>
            {d.status === 'submitted' ? 'Save changes' : 'Send my details'}
          </Button>
        </Group>
      </Stack>
    </Paper>
  );
}

function DocumentsStep({ d, token, onDone }) {
  const [kind, setKind] = useState('citizenship');
  const [busy, setBusy] = useState(false);
  const upload = async (file) => {
    if (!file) return;
    setBusy(true);
    try {
      onDone(await preboarding.upload(token, { kind, filename: file.name, dataUrl: await fileToDataUrl(file) }));
      toast.ok('Uploaded.');
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Paper withBorder radius="md" p="md">
      <Stack>
        <Text fw={600}>Your documents</Text>
        <Text size="sm" c="dimmed">
          Citizenship, PAN card, a passport-size photo and your certificates. PDF, JPG or PNG up to 5 MB each.
        </Text>
        {d.files.map((f) => (
          <Group key={f.id} justify="space-between">
            <Text size="sm">
              {f.label}{' '}
              <Text span size="xs" c="dimmed">
                {f.filename}
              </Text>
            </Text>
            <Button
              size="compact-xs"
              variant="subtle"
              color="red"
              leftSection={<IconTrash size={12} />}
              onClick={async () => {
                try {
                  onDone(await preboarding.removeFile(token, f.id));
                } catch (e) {
                  toast.err(e);
                }
              }}
            >
              Remove
            </Button>
          </Group>
        ))}
        <Group align="flex-end">
          <Select label="Document" data={d.fileKinds} value={kind} onChange={(v) => setKind(v ?? 'other')} allowDeselect={false} w={240} />
          <FileButton onChange={upload} accept="application/pdf,image/jpeg,image/png">
            {(props) => (
              <Button {...props} variant="light" leftSection={<IconUpload size={16} />} loading={busy}>
                Upload
              </Button>
            )}
          </FileButton>
        </Group>
      </Stack>
    </Paper>
  );
}
