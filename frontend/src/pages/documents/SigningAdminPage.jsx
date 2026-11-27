import {
  ActionIcon,
  Alert,
  Badge,
  Button,
  Divider,
  Drawer,
  Grid,
  Group,
  Modal,
  MultiSelect,
  Paper,
  Progress,
  Radio,
  ScrollArea,
  SegmentedControl,
  Stack,
  Switch,
  Table,
  Text,
  Textarea,
  TextInput,
  Timeline,
} from '@mantine/core';
import {
  IconArrowDown,
  IconArrowUp,
  IconBell,
  IconCircleCheck,
  IconDownload,
  IconFileText,
  IconSend,
  IconShieldCheck,
  IconSignature,
  IconTrash,
  IconX,
} from '@tabler/icons-react';
import { useEffect, useState } from 'react';
import { employees as empApi } from '../../api';
import { esign, SIGNER_COLORS, SIGNER_STATUS, STATUS } from '../../api/esign';
import { nptDateOf } from '../../api/documents';
import { EmployeePicker } from '../../components/EmployeePicker';
import { EmptyState } from '../../components/EmptyState';
import { FileUpload } from '../../components/FileUpload';
import { SectionTitle } from '../../components/PageHeader';
import { EditableBox, PdfPages } from '../../components/esign/PdfPages';
import { fmtDate, fmtTime } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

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
        style={{ alignSelf: 'flex-start' }}
      />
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
        <RequestEditor
          draft={editing.id ? editing : null}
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
        onEdit={(r) => {
          setOpenId(null);
          setEditing(r);
        }}
      />
    </Stack>
  );
}

const FIELD = {
  signature: { label: 'Signature', w: 0.3, h: 0.08 },
  name: { label: 'Name', w: 0.28, h: 0.03 },
  date: { label: 'Date', w: 0.18, h: 0.03 },
  text: { label: 'Text', w: 0.28, h: 0.03 },
};

/**
 * Upload, signers and boxes; save as a draft or send.
 * Two modes: 'together' (one document, several people sign the same copy) and 'each' (the same PDF to many employees,
 * each signing their own copy, optionally countersigned by one person on every copy).
 */
function RequestEditor({ draft, onClose, onSaved }) {
  const [mode, setMode] = useState('together');
  const [file, setFile] = useState(null);
  const [title, setTitle] = useState(draft?.title ?? '');
  const [message, setMessage] = useState(draft?.message ?? '');
  const [dueOn, setDueOn] = useState(draft?.dueOn ?? '');
  const [sequential, setSequential] = useState(draft?.sequential ?? false);
  // 'together': real people. 'each': [{each: true}, optional countersigner].
  const [signers, setSigners] = useState(
    draft?.signers.map((s) => ({ employeeId: s.employeeId, name: s.name, placements: s.placements })) ?? [],
  );
  const [eachRole, setEachRole] = useState({ each: true, name: 'Each employee', placements: [] });
  const [recipients, setRecipients] = useState([]);
  const [employees, setEmployees] = useState([]);
  const [active, setActive] = useState(0);
  const [field, setField] = useState('signature');
  const [textLabel, setTextLabel] = useState('');
  const [textRequired, setTextRequired] = useState(true);
  const [selected, setSelected] = useState(null); // [roleIndex, boxIndex]
  const [picker, setPicker] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    empApi
      .list({ status: 'active' })
      .then((r) => setEmployees(r.employees))
      .catch(() => setEmployees([]));
  }, []);

  const each = mode === 'each';
  // The rows boxes belong to, in order.
  const roles = each ? [eachRole, ...signers.slice(0, 1)] : signers;
  const setRole = (i, fn) => {
    if (each && i === 0) setEachRole((r) => fn(r));
    else setSigners((xs) => xs.map((s, j) => (j === (each ? i - 1 : i) ? fn(s) : s)));
  };

  const pdfUrl = draft ? esign.originalUrl(draft.id) : file ? esign.uploadUrl(file.id) : null;

  const addSigner = (id, emp) => {
    if (!id) return;
    setPicker(null);
    if (signers.some((s) => s.employeeId === id)) return toast.err(new Error('Already added.'));
    const name = emp?.name_en ?? 'Signer';
    if (each) {
      setSigners([{ employeeId: id, name, placements: [] }]);
      setActive(1);
    } else {
      setSigners((xs) => [...xs, { employeeId: id, name, placements: [] }]);
      setActive(signers.length);
    }
  };

  const move = (i, d) =>
    setSigners((xs) => {
      const ys = [...xs];
      [ys[i], ys[i + d]] = [ys[i + d], ys[i]];
      return ys;
    });

  const place = (page, fx, fy) => {
    if (!roles[active]) return toast.err(new Error('Add a signer first, then click where they sign.'));
    if (field === 'text' && !textLabel.trim()) return toast.err(new Error('Give the text field a label first, e.g. "Employee ID".'));
    if (roles[active].placements.length >= 10) return toast.err(new Error('A signer can have at most 10 fields.'));
    const { w, h } = FIELD[field];
    const box = { page, kind: field, x: Math.min(Math.max(fx - w / 2, 0), 1 - w), y: Math.min(Math.max(fy - h / 2, 0), 1 - h), w, h };
    if (field === 'text') Object.assign(box, { label: textLabel.trim(), required: textRequired });
    setRole(active, (s) => ({ ...s, placements: [...s.placements, box] }));
    setSelected([active, roles[active].placements.length]);
  };

  const removeBox = (ri, bi) => {
    setRole(ri, (s) => ({ ...s, placements: s.placements.filter((_, j) => j !== bi) }));
    setSelected(null);
  };
  const changeBox = (ri, bi, box) => setRole(ri, (s) => ({ ...s, placements: s.placements.map((b, j) => (j === bi ? box : b)) }));
  const boxLabel = (s, b) => `${s.name}: ${b.kind === 'text' ? b.label || 'Text' : FIELD[b.kind ?? 'signature'].label}`;

  const save = async (send) => {
    setBusy(true);
    try {
      if (each) {
        const counter = signers[0];
        const r = await esign.bulk({
          fileId: file?.id,
          title: title.trim(),
          message: message.trim() || null,
          dueOn: dueOn || null,
          employeeIds: recipients,
          placements: eachRole.placements,
          countersigner: counter ? { employeeId: counter.employeeId, placements: counter.placements } : null,
          send,
        });
        toast.ok(
          `${r.created} cop${r.created === 1 ? 'y' : 'ies'} ${send ? 'sent' : 'saved as drafts'}` +
            (r.skipped.length ? `; ${r.skipped.length} skipped (no sign-in or left the company).` : '.'),
        );
        onSaved({ batchId: r.batchId });
        return;
      }
      const body = {
        title: title.trim(),
        message: message.trim() || null,
        sequential,
        dueOn: dueOn || null,
        send,
        signers: signers.map((s) => ({ employeeId: s.employeeId, placements: s.placements })),
      };
      const r = draft ? await esign.update(draft.id, body) : await esign.create({ ...body, fileId: file?.id });
      toast.ok(send ? `${body.title} sent for signing.` : 'Draft saved.');
      onSaved(r.request);
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };

  const hasSig = (s) => s.placements.some((b) => (b.kind ?? 'signature') === 'signature');
  const ready = title.trim() && (draft || file) && (each ? recipients.length > 0 : signers.length > 0);
  const allPlaced = roles.length > 0 && roles.every(hasSig);
  const empOptions = employees.map((e) => ({ value: e.id, label: `${e.name_en} (${e.emp_code})` }));

  return (
    <Modal
      opened
      onClose={busy ? () => undefined : onClose}
      fullScreen
      title={<Text fw={700}>{draft ? 'Edit draft' : 'Send a document for signing'}</Text>}
    >
      <Grid gutter="lg">
        <Grid.Col span={{ base: 12, md: 4 }}>
          <Stack gap="sm">
            {!draft ? (
              <>
                <SegmentedControl
                  fullWidth
                  value={mode}
                  onChange={(m) => {
                    setMode(m);
                    setSigners([]);
                    setEachRole((r) => ({ ...r, placements: [] }));
                    setActive(0);
                  }}
                  data={[
                    { value: 'together', label: 'Signed together' },
                    { value: 'each', label: 'Each signs own copy' },
                  ]}
                />
                <Text size="xs" c="dimmed">
                  {each
                    ? 'The same PDF goes to every employee you choose; each signs their own copy (e.g. a policy or NDA). Optionally one person countersigns every copy.'
                    : 'One copy that several people sign, e.g. an agreement signed by the employee, their manager and HR.'}
                </Text>
                <div>
                  <Text size="sm" fw={500} mb={4}>
                    PDF to sign
                  </Text>
                  <FileUpload
                    purpose="signature_document"
                    accept="application/pdf"
                    value={file}
                    onChange={setFile}
                    label="Upload PDF (max 4 MB)"
                  />
                </div>
              </>
            ) : null}
            <TextInput
              label="Title"
              required
              value={title}
              onChange={(e) => setTitle(e.currentTarget.value)}
              maxLength={200}
              placeholder="Employment agreement"
            />
            <Textarea
              label="Message to signers"
              value={message}
              onChange={(e) => setMessage(e.currentTarget.value)}
              maxLength={2000}
              autosize
              minRows={2}
            />
            <TextInput label="Due date" type="date" value={dueOn} onChange={(e) => setDueOn(e.currentTarget.value)} />

            {each ? (
              <>
                <MultiSelect
                  label={`Employees (${recipients.length})`}
                  searchable
                  clearable
                  data={empOptions}
                  value={recipients}
                  onChange={setRecipients}
                  placeholder="Search by name or code"
                  maxDropdownHeight={260}
                  hidePickedOptions
                />
                <Group gap="xs">
                  <Button size="compact-xs" variant="light" onClick={() => setRecipients(employees.map((e) => e.id))}>
                    All active employees ({employees.length})
                  </Button>
                  {recipients.length ? (
                    <Button size="compact-xs" variant="subtle" color="gray" onClick={() => setRecipients([])}>
                      Clear
                    </Button>
                  ) : null}
                </Group>
              </>
            ) : (
              <Switch
                checked={sequential}
                onChange={(e) => setSequential(e.currentTarget.checked)}
                label="Sign in order"
                description="Each signer is asked only after the one before has signed."
              />
            )}

            <Divider label={each ? 'Who signs each copy' : 'Signers'} labelPosition="left" />
            <Radio.Group value={String(active)} onChange={(v) => setActive(Number(v))}>
              <Stack gap={6}>
                {roles.map((s, i) => (
                  <Paper
                    key={s.employeeId ?? 'each'}
                    withBorder
                    p={8}
                    radius="md"
                    style={{ borderLeft: `4px solid ${SIGNER_COLORS[i % SIGNER_COLORS.length]}` }}
                  >
                    <Group justify="space-between" wrap="nowrap" gap={4}>
                      <Radio
                        value={String(i)}
                        label={
                          each ? (s.each ? `1. ${s.name}` : `2. ${s.name} (countersigns)`) : `${sequential ? `${i + 1}. ` : ''}${s.name}`
                        }
                      />
                      <Group gap={2} wrap="nowrap">
                        <Badge size="xs" variant="light" color={hasSig(s) ? 'green' : 'orange'}>
                          {s.placements.length ? `${s.placements.length} field${s.placements.length > 1 ? 's' : ''}` : 'no box'}
                        </Badge>
                        {!each ? (
                          <>
                            <ActionIcon
                              size="sm"
                              variant="subtle"
                              color="gray"
                              disabled={i === 0}
                              onClick={() => move(i, -1)}
                              aria-label="Move up"
                            >
                              <IconArrowUp size={14} />
                            </ActionIcon>
                            <ActionIcon
                              size="sm"
                              variant="subtle"
                              color="gray"
                              disabled={i === signers.length - 1}
                              onClick={() => move(i, 1)}
                              aria-label="Move down"
                            >
                              <IconArrowDown size={14} />
                            </ActionIcon>
                          </>
                        ) : null}
                        {!s.each ? (
                          <ActionIcon
                            size="sm"
                            variant="subtle"
                            color="red"
                            aria-label="Remove signer"
                            onClick={() => {
                              setSigners((xs) => xs.filter((x) => x.employeeId !== s.employeeId));
                              setActive(0);
                            }}
                          >
                            <IconTrash size={14} />
                          </ActionIcon>
                        ) : null}
                      </Group>
                    </Group>
                  </Paper>
                ))}
              </Stack>
            </Radio.Group>
            {each ? (
              signers.length ? null : (
                <EmployeePicker label="Countersigner (optional)" value={picker} onChange={addSigner} />
              )
            ) : (
              <EmployeePicker label="Add a signer" value={picker} onChange={addSigner} />
            )}

            <Divider label="Place fields" labelPosition="left" />
            <SegmentedControl
              size="xs"
              value={field}
              onChange={setField}
              data={Object.entries(FIELD).map(([value, f]) => ({ value, label: f.label }))}
            />
            {field === 'text' ? (
              <Group gap="xs" align="flex-end" wrap="nowrap">
                <TextInput
                  size="xs"
                  label="Field label"
                  placeholder="Employee ID, Address, PAN…"
                  value={textLabel}
                  onChange={(e) => setTextLabel(e.currentTarget.value)}
                  maxLength={60}
                  style={{ flex: 1 }}
                />
                <Switch
                  size="xs"
                  label="Required"
                  checked={textRequired}
                  onChange={(e) => setTextRequired(e.currentTarget.checked)}
                  mb={6}
                />
              </Group>
            ) : null}
            <Alert variant="light" color="blue" p="xs">
              <Text size="xs">
                Pick who the field is for, choose a field type, then click on the document. Drag a box to move it and pull its corner to
                resize; × removes it. Name and date are pre-filled for the signer and can be edited; text fields are typed by the signer.
                Everyone needs at least one signature box.
              </Text>
            </Alert>
            <Group justify="flex-end" mt="sm">
              <Button variant="default" onClick={() => save(false)} loading={busy} disabled={!ready}>
                Save draft
              </Button>
              <Button leftSection={<IconSend {...ICON} />} onClick={() => save(true)} loading={busy} disabled={!ready || !allPlaced}>
                {each ? `Send ${recipients.length || ''} cop${recipients.length === 1 ? 'y' : 'ies'}` : 'Send'}
              </Button>
            </Group>
          </Stack>
        </Grid.Col>
        <Grid.Col span={{ base: 12, md: 8 }}>
          {pdfUrl ? (
            <PdfPages
              url={pdfUrl}
              onPageClick={place}
              overlay={(page) =>
                roles.flatMap((s, si) =>
                  s.placements.map((b, bi) =>
                    b.page === page ? (
                      <EditableBox
                        key={`${si}-${bi}`}
                        box={b}
                        color={SIGNER_COLORS[si % SIGNER_COLORS.length]}
                        label={boxLabel(s, b)}
                        selected={selected?.[0] === si && selected?.[1] === bi}
                        onSelect={() => {
                          setActive(si);
                          setSelected([si, bi]);
                        }}
                        onChange={(nb) => changeBox(si, bi, nb)}
                        onRemove={() => removeBox(si, bi)}
                      />
                    ) : null,
                  ),
                )
              }
            />
          ) : (
            <EmptyState
              icon={<IconFileText size={28} stroke={1.4} />}
              title="Upload a PDF"
              hint="Its pages appear here so you can place the signature boxes."
            />
          )}
        </Grid.Col>
      </Grid>
    </Modal>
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
                  <Badge variant="light" color={SIGNER_STATUS[s.status]?.color}>
                    {s.myTurn ? 'Their turn' : SIGNER_STATUS[s.status]?.label}
                  </Badge>
                </Group>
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
      return `${who} edited the draft`;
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
