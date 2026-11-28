import {
  Alert,
  Badge,
  Box,
  Button,
  Checkbox,
  Divider,
  Grid,
  Group,
  Modal,
  Paper,
  PasswordInput,
  Progress,
  Stack,
  Text,
  Textarea,
  ThemeIcon,
} from '@mantine/core';
import {
  IconArrowRight,
  IconCircleCheck,
  IconCircleDashed,
  IconDownload,
  IconFileText,
  IconLock,
  IconSignature,
} from '@tabler/icons-react';
import { useEffect, useMemo, useState } from 'react';
import { nptDateOf } from '../../api/documents';
import { esign, SIGNER_COLORS, STATUS } from '../../api/esign';
import { useAuth } from '../../auth/AuthProvider';
import { EmptyState } from '../../components/EmptyState';
import { SectionTitle } from '../../components/PageHeader';
import { PageBox, PdfPages } from '../../components/esign/PdfPages';
import { SignaturePad } from '../../components/esign/SignaturePad';
import { fmtDate, todayNpt } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

const ICON = { size: 16, stroke: 1.6 };
const CONSENT =
  'I have read this document and agree to sign it electronically. My electronic signature is as binding as my handwritten signature.';
const KIND_LABEL = { signature: 'Signature', name: 'Full name', date: 'Date', text: 'Text' };

/** Documents HR sent me to sign: waiting ones first, then signed copies to download. */
export default function MySigningPage() {
  const q = useQuery(() => esign.mine(), []);
  const [open, setOpen] = useState(null);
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
                    {turn ? 'Review and sign' : 'Open'}
                  </Button>
                </Group>
              </Group>
            </Paper>
          );
        })}
      </Stack>
      {open ? (
        <SignModal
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

function defaultValue(kind, me) {
  if (kind === 'name') return me.name;
  if (kind === 'date') return fmtDate(todayNpt());
  return '';
}

/** The signing screen: the document with my fields on it, a checklist, adopting a signature, then confirm and sign. */
function SignModal({ id, onClose, onDone }) {
  const { user } = useAuth();
  const q = useQuery(() => esign.get(id), [id]);
  const r = q.data?.request;
  const me = r?.me;
  const canSign = !!me?.myTurn;

  const fields = useMemo(() => (me?.placements ?? []).map((p, index) => ({ ...p, kind: p.kind ?? 'signature', index })), [me]);
  const [values, setValues] = useState({});
  const [signature, setSignature] = useState(null);
  const [fromSaved, setFromSaved] = useState(false);
  const [remember, setRemember] = useState(true);
  const saved = useQuery(() => esign.mySignature(), []);
  const [adopting, setAdopting] = useState(false);
  const [draft, setDraft] = useState(null);
  const [finishing, setFinishing] = useState(false);
  const [consent, setConsent] = useState(false);
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [declining, setDeclining] = useState(false);
  const [reason, setReason] = useState('');
  const [focus, setFocus] = useState(null);

  // A saved signature is used straight away; the signer can still change it for this document.
  useEffect(() => {
    const s = saved.data?.signature;
    if (s && !signature && canSign) {
      setSignature(s);
      setFromSaved(true);
    }
  }, [saved.data, canSign]); // eslint-disable-line react-hooks/exhaustive-deps

  // Pre-fill name and date once the request has loaded; the signer can change them.
  useEffect(() => {
    if (!me) return;
    setValues((v) => {
      const next = { ...v };
      for (const f of fields) if (f.kind !== 'signature' && next[f.index] === undefined) next[f.index] = defaultValue(f.kind, me);
      return next;
    });
    if (!me.viewedAt && r?.status === 'sent') esign.viewed(id).catch(() => undefined);
  }, [me, fields, id, r?.status]);

  const required = (f) => f.kind !== 'text' || f.required !== false;
  const done = (f) => (f.kind === 'signature' ? !!signature : !!(values[f.index] ?? '').trim());
  const requiredFields = fields.filter(required);
  const todo = requiredFields.filter((f) => !done(f));
  const completed = requiredFields.length - todo.length;

  const openAdopt = () => {
    setDraft(null);
    setRemember(!saved.data?.signature);
    setAdopting(true);
  };

  const goTo = (f) => {
    if (!f) return;
    setFocus(f.index);
    const el = document.getElementById(`esign-field-${f.index}`);
    el?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    if (f.kind === 'signature' && !signature) setTimeout(openAdopt, 350);
    else setTimeout(() => el?.querySelector('input')?.focus(), 350);
  };

  const sign = async () => {
    setBusy(true);
    try {
      const res = await esign.sign(id, {
        signature,
        consent,
        password,
        values: fields.filter((f) => f.kind !== 'signature').map((f) => ({ index: f.index, value: (values[f.index] ?? '').trim() })),
      });
      toast.ok(res.request.status === 'completed' ? 'Signed. Everyone has signed; your copy is ready.' : 'Signed. Thank you.');
      onDone();
    } catch (e) {
      toast.err(e);
      setPassword('');
    } finally {
      setBusy(false);
    }
  };

  const decline = async () => {
    setBusy(true);
    try {
      await esign.decline(id, reason.trim());
      toast.ok('You declined to sign. HR has been told.');
      onDone();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };

  const myIndex = r ? r.signers.findIndex((s) => s.id === me?.id) : -1;
  const color = SIGNER_COLORS[(myIndex < 0 ? 0 : myIndex) % SIGNER_COLORS.length];
  // What I entered, once signed; signatures from before typed values were kept show my name and the signing date.
  const signedValue = (f) => {
    if (me?.status !== 'signed') return '';
    const v = (me.fieldValues ?? [])[f.index];
    if (v) return v;
    if (f.kind === 'name') return me.name;
    if (f.kind === 'date' && me.signedAt) return fmtDate(nptDateOf(me.signedAt));
    return '';
  };
  const fieldLabel = (f) => (f.kind === 'text' ? f.label || 'Text' : KIND_LABEL[f.kind]);

  const overlay = (page) => {
    if (!r || r.status === 'completed') return null;
    const boxes = [];
    // Other signers' fields, faint, so the signer sees the whole layout.
    r.signers.forEach((s, si) => {
      if (s.id === me?.id) return;
      s.placements.forEach((b, bi) => {
        if (b.page !== page) return;
        const signedIt = s.status === 'signed';
        boxes.push(
          <PageBox key={`o-${si}-${bi}`} box={b} color={signedIt ? '#2b8a3e' : '#9aa2ad'} dashed={!signedIt} label={s.name}>
            <span
              style={{ fontSize: 11, fontWeight: 600, padding: '0 4px', color: signedIt ? '#2b8a3e' : '#868e96', whiteSpace: 'nowrap' }}
            >
              {signedIt ? `✓ Signed by ${s.name}` : `${s.name} signs here`}
            </span>
          </PageBox>,
        );
      });
    });
    if (!me) return boxes;
    for (const f of fields) {
      if (f.page !== page) continue;
      if (f.kind === 'signature') {
        boxes.push(
          <PageBox
            key={f.index}
            id={`esign-field-${f.index}`}
            box={f}
            color={color}
            highlight={focus === f.index}
            label="Signature"
            onClick={canSign ? openAdopt : undefined}
          >
            {(canSign ? signature : me.signatureImage) ? (
              <img
                src={canSign ? signature : me.signatureImage}
                alt="Your signature"
                style={{ maxWidth: '100%', maxHeight: '100%', margin: 'auto', display: 'block' }}
              />
            ) : canSign ? (
              <Group gap={4} wrap="nowrap" px={6} style={{ color, fontSize: 12, fontWeight: 700 }}>
                <IconSignature size={14} /> Click to sign
              </Group>
            ) : null}
          </PageBox>,
        );
      } else {
        const label = fieldLabel(f);
        boxes.push(
          <PageBox
            key={f.index}
            id={`esign-field-${f.index}`}
            box={f}
            color={done(f) || !required(f) ? color : '#e8590c'}
            highlight={focus === f.index}
            label={label}
          >
            {canSign ? (
              <input
                aria-label={label}
                value={values[f.index] ?? ''}
                placeholder={label + (required(f) ? ' *' : '')}
                maxLength={200}
                onFocus={() => setFocus(f.index)}
                onChange={(e) => {
                  const v = e.currentTarget.value;
                  setValues((x) => ({ ...x, [f.index]: v }));
                }}
                style={{
                  width: '100%',
                  height: '100%',
                  border: 'none',
                  outline: 'none',
                  background: 'transparent',
                  padding: '0 4px',
                  fontSize: 13,
                  color: '#111827',
                  fontFamily: 'Helvetica, Arial, sans-serif',
                }}
              />
            ) : (
              <span style={{ fontSize: 13, padding: '0 4px', color: '#111827', fontFamily: 'Helvetica, Arial, sans-serif' }}>
                {signedValue(f) || <span style={{ fontSize: 11, color }}>{label}</span>}
              </span>
            )}
          </PageBox>,
        );
      }
    }
    return boxes;
  };

  return (
    <Modal opened onClose={busy ? () => undefined : onClose} fullScreen title={<Text fw={700}>{r?.title ?? 'Document'}</Text>}>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      {r ? (
        <Grid gutter="lg">
          <Grid.Col span={{ base: 12, md: 8 }} order={{ base: 2, md: 1 }}>
            <PdfPages url={r.status === 'completed' ? esign.signedUrl(id) : esign.originalUrl(id)} overlay={overlay} />
            {fields.some((f) => f.page === -1) && r.status !== 'completed' ? (
              <Text size="xs" c="dimmed" ta="center" mt="xs">
                Some of your fields go on the signing certificate page added at the end.
              </Text>
            ) : null}
          </Grid.Col>
          <Grid.Col span={{ base: 12, md: 4 }} order={{ base: 1, md: 2 }}>
            <Stack gap="sm" style={{ position: 'sticky', top: 60 }}>
              {r.message ? (
                <Alert variant="light" color="blue" title="Message from HR">
                  <Text size="sm" style={{ whiteSpace: 'pre-wrap' }}>
                    {r.message}
                  </Text>
                </Alert>
              ) : null}

              {canSign ? (
                <Paper withBorder radius="md" p="md">
                  <Stack gap="sm">
                    <Group justify="space-between">
                      <Text fw={700}>Complete your fields</Text>
                      <Text size="sm" c="dimmed">
                        {completed} of {requiredFields.length}
                      </Text>
                    </Group>
                    <Progress
                      value={requiredFields.length ? (100 * completed) / requiredFields.length : 100}
                      color={todo.length ? 'blue' : 'green'}
                    />
                    <Stack gap={4}>
                      {fields.map((f) => (
                        <Group key={f.index} gap={8} wrap="nowrap" style={{ cursor: 'pointer' }} onClick={() => goTo(f)}>
                          <ThemeIcon size={20} radius="xl" variant="light" color={done(f) ? 'green' : required(f) ? 'orange' : 'gray'}>
                            {done(f) ? <IconCircleCheck size={14} /> : <IconCircleDashed size={14} />}
                          </ThemeIcon>
                          <Text size="sm" style={{ flex: 1 }}>
                            {fieldLabel(f)}
                            {!required(f) ? ' (optional)' : ''}
                          </Text>
                          <Text size="xs" c="dimmed">
                            {f.page === -1 ? 'certificate page' : `page ${f.page + 1}`}
                          </Text>
                        </Group>
                      ))}
                    </Stack>
                    {signature ? (
                      <Box>
                        <Text size="xs" c="dimmed" mb={4}>
                          {fromSaved ? 'Your saved signature' : 'Your signature'}
                        </Text>
                        <Group justify="space-between" wrap="nowrap">
                          <Box
                            style={{
                              background: '#fff',
                              border: '1px solid var(--mantine-color-gray-3)',
                              borderRadius: 6,
                              padding: 4,
                              flex: 1,
                            }}
                          >
                            <img src={signature} alt="Your signature" style={{ maxHeight: 54, maxWidth: '100%', display: 'block' }} />
                          </Box>
                          <Button size="compact-xs" variant="subtle" onClick={openAdopt}>
                            Change
                          </Button>
                        </Group>
                      </Box>
                    ) : null}
                    {todo.length ? (
                      <Button rightSection={<IconArrowRight {...ICON} />} onClick={() => goTo(todo[0])}>
                        {todo[0].kind === 'signature' ? 'Adopt your signature' : `Next: ${fieldLabel(todo[0])}`}
                      </Button>
                    ) : (
                      <Button color="green" leftSection={<IconLock {...ICON} />} onClick={() => setFinishing(true)}>
                        Finish and sign
                      </Button>
                    )}
                    <Divider />
                    <Group justify="space-between">
                      <Button
                        component="a"
                        href={esign.originalUrl(id, true)}
                        variant="subtle"
                        size="xs"
                        leftSection={<IconDownload {...ICON} />}
                      >
                        Download to read
                      </Button>
                      <Button variant="subtle" color="red" size="xs" onClick={() => setDeclining(true)} disabled={busy}>
                        Decline to sign
                      </Button>
                    </Group>
                  </Stack>
                </Paper>
              ) : (
                <Paper withBorder radius="md" p="md">
                  <Stack gap="xs">
                    <Alert variant="light" color={me?.status === 'signed' ? 'green' : 'gray'} p="xs">
                      {me?.status === 'signed'
                        ? `You signed on ${fmtDate(nptDateOf(me.signedAt))}.`
                        : r.status !== 'sent'
                          ? `This document is ${STATUS[r.status]?.label.toLowerCase()}.`
                          : 'It is not your turn yet: this document is signed in order.'}
                    </Alert>
                    {r.status === 'completed' ? (
                      <Button component="a" href={esign.signedUrl(id, true)} leftSection={<IconDownload {...ICON} />}>
                        Download signed copy
                      </Button>
                    ) : (
                      <Button component="a" href={esign.originalUrl(id, true)} variant="default" leftSection={<IconDownload {...ICON} />}>
                        Download to read
                      </Button>
                    )}
                    <Text size="xs" c="dimmed">
                      {r.signed} of {r.total} signed: {r.signers.map((s) => `${s.name} (${s.status})`).join(', ')}
                    </Text>
                  </Stack>
                </Paper>
              )}
            </Stack>
          </Grid.Col>
        </Grid>
      ) : null}

      <Modal opened={adopting} onClose={() => setAdopting(false)} title={<Text fw={700}>Adopt your signature</Text>} size="lg" centered>
        <Stack>
          <SignaturePad defaultName={user?.name ?? me?.name ?? ''} onChange={setDraft} />
          <Text size="xs" c="dimmed">
            This signature goes in every signature box for you on this document.
          </Text>
          <Checkbox
            checked={remember}
            onChange={(e) => setRemember(e.currentTarget.checked)}
            label={saved.data?.signature ? 'Also replace my saved signature with this one' : 'Save as my signature for future documents'}
          />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setAdopting(false)}>
              Cancel
            </Button>
            <Button
              disabled={!draft}
              onClick={() => {
                setSignature(draft);
                setFromSaved(false);
                setAdopting(false);
                if (remember) {
                  esign
                    .saveMySignature(draft)
                    .then((r) => {
                      saved.setData(r);
                      setFromSaved(true);
                      toast.ok('Saved as your signature for future documents.');
                    })
                    .catch((e) => toast.err(e));
                }
                const next = fields.find((f) => f.kind !== 'signature' && required(f) && !(values[f.index] ?? '').trim());
                if (next) setTimeout(() => goTo(next), 200);
              }}
            >
              Adopt signature
            </Button>
          </Group>
        </Stack>
      </Modal>

      <Modal opened={finishing} onClose={() => !busy && setFinishing(false)} title={<Text fw={700}>Confirm and sign</Text>} centered>
        <Stack>
          <Checkbox checked={consent} onChange={(e) => setConsent(e.currentTarget.checked)} label={<Text size="sm">{CONSENT}</Text>} />
          <PasswordInput
            label="Your Hajiri password"
            description="Asked again so that only you can sign with your account."
            value={password}
            onChange={(e) => setPassword(e.currentTarget.value)}
            autoComplete="current-password"
            data-autofocus
            onKeyDown={(e) => {
              if (e.key === 'Enter' && consent && password && signature && !todo.length) sign();
            }}
          />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setFinishing(false)} disabled={busy}>
              Back
            </Button>
            <Button
              color="green"
              onClick={sign}
              loading={busy}
              disabled={!consent || !password || !signature || todo.length > 0}
              leftSection={<IconSignature {...ICON} />}
            >
              Sign document
            </Button>
          </Group>
        </Stack>
      </Modal>

      <Modal opened={declining} onClose={() => setDeclining(false)} title="Decline to sign?" centered>
        <Stack>
          <Text size="sm">The document will be stopped and HR told why. They can send a corrected copy.</Text>
          <Textarea label="Reason" required value={reason} onChange={(e) => setReason(e.currentTarget.value)} maxLength={500} />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setDeclining(false)}>
              Cancel
            </Button>
            <Button color="red" disabled={!reason.trim()} loading={busy} onClick={decline}>
              Decline
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Modal>
  );
}
