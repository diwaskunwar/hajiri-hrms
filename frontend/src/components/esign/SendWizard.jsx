import {
  ActionIcon,
  Alert,
  Button,
  Group,
  Modal,
  MultiSelect,
  Paper,
  SegmentedControl,
  Stack,
  Stepper,
  Switch,
  Text,
  Textarea,
  TextInput,
} from '@mantine/core';
import { IconArrowDown, IconArrowLeft, IconArrowRight, IconArrowUp, IconSend, IconTrash } from '@tabler/icons-react';
import { useEffect, useMemo, useState } from 'react';
import { employees as empApi } from '../../api';
import { esign, SIGNER_COLORS } from '../../api/esign';
import { toast } from '../../lib/toast';
import { EmployeePicker } from '../EmployeePicker';
import { FileUpload } from '../FileUpload';
import { FieldEditor } from './FieldEditor';
import { LetterEditor } from './LetterEditor';
import { cleanBox, FIELD_TYPES, FitWindow, kindOf } from './fields';

const STEPS = ['Document', 'Signers', 'Place fields', 'Review and send'];

/**
 * Send a PDF for signing, in four steps: the document, who signs (in order or together), where each person signs
 * and fills in, then the message and send. Two ways to send: one copy several people sign together, or the same PDF
 * to many employees, each signing their own copy (optionally countersigned by one person on every copy).
 * The document is an uploaded PDF, or a letter template (appointment, offer, NDA...) filled in for one employee:
 * the server makes the PDF with fields on the letter's places to sign, as a draft HR then checks and sends.
 * `draft` reopens a saved draft (its PDF stays); `startStep` opens it at a step (2: the fields, for sending again).
 */
export function SendWizard({ draft: initialDraft, startStep = 0, onClose, onSaved }) {
  const [step, setStep] = useState(startStep);
  // The draft being edited: the one reopened, or the one a letter template was made into.
  const [draft, setDraft] = useState(initialDraft ?? null);
  const [source, setSource] = useState('upload'); // 'upload' | 'letter'
  const [letter, setLetter] = useState({ templateId: null, subject: '', body: '', name: '' });
  const [letterFor, setLetterFor] = useState(null); // {id, name}
  const [signatory, setSignatory] = useState(null); // {id, name}
  const [built, setBuilt] = useState(null); // what the current draft was made from
  const [missing, setMissing] = useState([]);
  const [version, setVersion] = useState(0);
  const [mode, setMode] = useState('together');
  const [file, setFile] = useState(null);
  const [title, setTitle] = useState(draft?.title ?? '');
  const [message, setMessage] = useState(draft?.message ?? '');
  const [dueOn, setDueOn] = useState(draft?.dueOn ?? '');
  const [sequential, setSequential] = useState(draft?.sequential ?? false);
  const [signers, setSigners] = useState(
    draft?.signers.map((s) => ({ employeeId: s.employeeId, name: s.name, placements: s.placements })) ?? [],
  );
  const [eachRole, setEachRole] = useState({ each: true, employeeId: 'each', name: 'Each employee', placements: [] });
  const [recipients, setRecipients] = useState([]);
  const [employees, setEmployees] = useState([]);
  const [active, setActive] = useState(0);
  const [picker, setPicker] = useState(null);
  const [busy, setBusy] = useState(false);
  const each = mode === 'each' && source === 'upload';
  const fromLetter = source === 'letter' && !initialDraft;

  useEffect(() => {
    empApi
      .list({ status: 'active' })
      .then((r) => setEmployees(r.employees))
      .catch(() => setEmployees([]));
  }, []);

  // The people fields belong to, in order, each with their colour.
  const roles = useMemo(() => {
    const list = each ? [eachRole, ...signers.slice(0, 1)] : signers;
    return list.map((s, i) => ({
      ...s,
      key: s.employeeId,
      color: SIGNER_COLORS[i % SIGNER_COLORS.length],
      name: each && !s.each ? `${s.name} (countersigns)` : s.name,
    }));
  }, [each, eachRole, signers]);

  const setRole = (i, fn) => {
    if (each && i === 0) setEachRole((r) => fn(r));
    else setSigners((xs) => xs.map((s, j) => (j === (each ? i - 1 : i) ? fn(s) : s)));
  };

  // A remade letter keeps its draft id: the version makes the page fetch the new PDF.
  const pdfUrl = draft ? `${esign.originalUrl(draft.id)}?v=${version}` : file ? esign.uploadUrl(file.id) : null;

  const addSigner = (id, emp) => {
    if (!id) return;
    setPicker(null);
    if (signers.some((s) => s.employeeId === id)) return toast.err(new Error('Already added.'));
    const s = { employeeId: id, name: emp?.name_en ?? 'Signer', placements: [] };
    if (each) setSigners([s]);
    else setSigners((xs) => [...xs, s]);
  };
  const move = (i, d) =>
    setSigners((xs) => {
      const ys = [...xs];
      [ys[i], ys[i + d]] = [ys[i + d], ys[i]];
      return ys;
    });

  // What is missing before each step can be left.
  const hasSig = (r) => r.placements.some((b) => kindOf(b) === 'signature');
  const unnamed = roles.flatMap((r) =>
    r.placements.filter((b) => FIELD_TYPES[kindOf(b)].labelled && kindOf(b) !== 'checkbox' && !(b.label ?? '').trim()),
  );
  const badSelect = roles.flatMap((r) =>
    r.placements.filter((b) => kindOf(b) === 'select' && (b.options ?? []).filter((o) => o.trim()).length < 2),
  );
  const blockers = [
    fromLetter
      ? !letter.templateId || !letter.body.trim()
        ? 'Choose a letter template.'
        : null
      : !title.trim() || !(draft || file)
        ? 'Upload the PDF and give it a title.'
        : null,
    fromLetter
      ? !letterFor
        ? 'Choose the employee the letter is for.'
        : null
      : (each ? !recipients.length : !signers.length)
        ? each
          ? 'Choose the employees.'
          : 'Add at least one signer.'
        : null,
    !roles.length
      ? 'Add at least one signer.'
      : !roles.every(hasSig)
        ? `Place a signature for ${roles.filter((r) => !hasSig(r)).map((r) => r.name).join(', ')}.`
        : unnamed.length
          ? 'Give every text, number and dropdown field a label, so people know what to fill in.'
          : badSelect.length
            ? 'Every dropdown needs at least two choices.'
            : null,
    null,
  ];
  const canLeave = (i) => !blockers[i];

  // Make (or remake) the letter's PDF and draft when its text, employee or signatory changed.
  const buildLetter = async () => {
    const key = JSON.stringify([letter.templateId, letter.subject, letter.body, letterFor?.id, signatory?.id]);
    if (draft && built === key) return true;
    setBusy(true);
    try {
      const r = await esign.fromLetter({
        templateId: letter.templateId,
        subject: letter.subject,
        body: letter.body,
        employeeId: letterFor.id,
        signatoryEmployeeId: signatory?.id ?? null,
        draftId: draft?.id ?? null,
      });
      const d = r.request;
      setDraft(d);
      setBuilt(key);
      setVersion((v) => v + 1);
      setTitle(d.title);
      setSequential(d.sequential);
      setSigners(d.signers.map((x) => ({ employeeId: x.employeeId, name: x.name, placements: x.placements })));
      setMissing(r.missing);
      setActive(0);
      return true;
    } catch (e) {
      toast.err(e);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const next = async () => {
    if (step === 1 && fromLetter && !(await buildLetter())) return;
    setStep(step + 1);
  };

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
          placements: eachRole.placements.map(cleanBox),
          countersigner: counter ? { employeeId: counter.employeeId, placements: counter.placements.map(cleanBox) } : null,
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
        signers: signers.map((s) => ({ employeeId: s.employeeId, placements: s.placements.map(cleanBox) })),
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

  const empOptions = employees.map((e) => ({ value: e.id, label: `${e.name_en} (${e.emp_code})` }));

  return (
    <Modal
      opened
      onClose={busy ? () => undefined : onClose}
      fullScreen
      scrollAreaComponent={FitWindow}
      classNames={{ body: 'hj-sw-body', content: 'hj-sw-content' }}
      title={<Text fw={700}>{initialDraft ? 'Edit draft' : 'Send a document for signing'}</Text>}
    >
      <Stepper active={step} onStepClick={(i) => (i < step || STEPS.slice(0, i).every((_, j) => canLeave(j))) && setStep(i)} size="sm" className="hj-sw-steps">
        {STEPS.map((s) => (
          <Stepper.Step key={s} label={s} />
        ))}
      </Stepper>

      <div className="hj-sw-main">
        {step === 0 ? (
          <div className="hj-sw-narrow">
            <Stack gap="md">
              {!initialDraft ? (
                <SegmentedControl
                  fullWidth
                  value={source}
                  onChange={(v) => {
                    setSource(v);
                    setMode('together');
                  }}
                  data={[
                    { value: 'upload', label: 'Upload a PDF' },
                    { value: 'letter', label: 'Use a letter template' },
                  ]}
                />
              ) : null}
              {fromLetter ? <LetterEditor value={letter} onChange={setLetter} /> : null}
              {!initialDraft && !fromLetter ? (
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
                  <Text size="sm" c="dimmed">
                    {each
                      ? 'The same PDF goes to every employee you choose; each signs their own copy (a policy, an NDA). One person can countersign every copy.'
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
                      onChange={(f) => {
                        setFile(f);
                        if (f && !title.trim()) setTitle((f.filename ?? f.name ?? '').replace(/\.pdf$/i, ''));
                      }}
                      label="Upload PDF (max 4 MB)"
                    />
                  </div>
                </>
              ) : null}
              {!fromLetter ? (
                <TextInput
                  label="Title"
                  required
                  value={title}
                  onChange={(e) => setTitle(e.currentTarget.value)}
                  maxLength={200}
                  placeholder="Employment agreement"
                />
              ) : null}
            </Stack>
          </div>
        ) : null}

        {step === 1 ? (
          <div className="hj-sw-narrow">
            <Stack gap="md">
              {fromLetter ? (
                <>
                  <EmployeePicker
                    label="The letter is for"
                    description="Their details fill the letter, and they sign it."
                    value={letterFor?.id ?? null}
                    onChange={(id, emp) => setLetterFor(id ? { id, name: emp?.name_en } : null)}
                  />
                  <EmployeePicker
                    label="Signs for the company"
                    description="Optional. Signs first; then the employee. Needed when the letter has a place for the company to sign."
                    value={signatory?.id ?? null}
                    onChange={(id, emp) => setSignatory(id ? { id, name: emp?.name_en } : null)}
                  />
                  <Text size="xs" c="dimmed">
                    Next makes the letter with their details and puts the signing fields on its places to sign. You can move them on the
                    next step.
                  </Text>
                </>
              ) : each ? (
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
                  {signers.length ? (
                    <SignerRow s={roles[1]} onRemove={() => setSigners([])} />
                  ) : (
                    <EmployeePicker label="Countersigner (optional)" value={picker} onChange={addSigner} />
                  )}
                </>
              ) : (
                <>
                  <EmployeePicker label="Add a signer" value={picker} onChange={addSigner} />
                  <Stack gap={6}>
                    {roles.map((s, i) => (
                      <SignerRow
                        key={s.key}
                        s={s}
                        n={sequential ? i + 1 : null}
                        onUp={i > 0 ? () => move(i, -1) : null}
                        onDown={i < roles.length - 1 ? () => move(i, 1) : null}
                        onRemove={() => {
                          setSigners((xs) => xs.filter((x) => x.employeeId !== s.employeeId));
                          setActive(0);
                        }}
                      />
                    ))}
                  </Stack>
                  {signers.length > 1 ? (
                    <Switch
                      checked={sequential}
                      onChange={(e) => setSequential(e.currentTarget.checked)}
                      label="Sign in order"
                      description="Each person is asked only after the one above has signed."
                    />
                  ) : null}
                </>
              )}
            </Stack>
          </div>
        ) : null}

        {step === 2 && pdfUrl ? (
          <FieldEditor url={pdfUrl} roles={roles} active={Math.min(active, roles.length - 1)} setActive={setActive} onChangeRole={setRole} />
        ) : null}

        {step === 3 ? (
          <div className="hj-sw-narrow">
            <Stack gap="md">
              {missing.length ? (
                <Alert color="yellow" title="Some details were blank in the letter">
                  {missing.join(', ')}. Fill them in the employee's profile, then go back to Signers and press Next to remake the letter.
                </Alert>
              ) : null}
              {fromLetter ? (
                <TextInput label="Title" value={title} onChange={(e) => setTitle(e.currentTarget.value)} maxLength={200} />
              ) : null}
              <Textarea
                label="Message to signers"
                description="Shown above the document when they open it."
                value={message}
                onChange={(e) => setMessage(e.currentTarget.value)}
                maxLength={2000}
                autosize
                minRows={2}
              />
              <TextInput
                label="Sign by"
                description="Reminders go out two days before and after."
                type="date"
                value={dueOn}
                onChange={(e) => setDueOn(e.currentTarget.value)}
              />
              <Paper withBorder p="sm" radius="md">
                <Text fw={700} mb={6}>
                  {title}
                </Text>
                <Stack gap={6}>
                  {roles.map((r, i) => (
                    <Group key={r.key} gap={8} wrap="nowrap">
                      <span className="hj-fe-dot" style={{ '--c': r.color }} />
                      <Text size="sm" style={{ flex: 1 }} truncate>
                        {!each && sequential ? `${i + 1}. ` : ''}
                        {r.each ? `Each of ${recipients.length} employees` : r.name}
                      </Text>
                      <Text size="xs" c="dimmed">
                        {summary(r.placements)}
                      </Text>
                    </Group>
                  ))}
                </Stack>
              </Paper>
            </Stack>
          </div>
        ) : null}
      </div>

      <Group justify="space-between" className="hj-sw-foot">
        <Button variant="default" leftSection={<IconArrowLeft size={16} />} onClick={() => (step ? setStep(step - 1) : onClose())} disabled={busy}>
          {step ? 'Back' : 'Cancel'}
        </Button>
        <Group gap="xs">
          {blockers[step] ? (
            <Text size="sm" c="dimmed" visibleFrom="sm">
              {blockers[step]}
            </Text>
          ) : step >= 2 && missing.length ? (
            <Text size="sm" c="orange.8" visibleFrom="sm" title={missing.join(', ')}>
              {missing.length} detail{missing.length > 1 ? 's' : ''} blank in the letter
            </Text>
          ) : null}
          {step >= 2 && !each ? (
            <Button variant="default" onClick={() => save(false)} loading={busy} disabled={!canLeave(0) || !canLeave(1)}>
              Save draft
            </Button>
          ) : null}
          {step < 3 ? (
            <Button rightSection={<IconArrowRight size={16} />} onClick={next} loading={busy && step === 1} disabled={!canLeave(step)}>
              Next
            </Button>
          ) : (
            <Button leftSection={<IconSend size={16} />} onClick={() => save(true)} loading={busy} disabled={![0, 1, 2].every(canLeave)}>
              {each ? `Send ${recipients.length} cop${recipients.length === 1 ? 'y' : 'ies'}` : 'Send'}
            </Button>
          )}
        </Group>
      </Group>
    </Modal>
  );
}

function summary(placements) {
  if (!placements.length) return 'no fields';
  const counts = {};
  for (const b of placements) counts[FIELD_TYPES[kindOf(b)].label] = (counts[FIELD_TYPES[kindOf(b)].label] ?? 0) + 1;
  return Object.entries(counts)
    .map(([k, n]) => (n > 1 ? `${n} ${k.toLowerCase()}s` : k.toLowerCase()))
    .join(', ');
}

function SignerRow({ s, n, onUp, onDown, onRemove }) {
  return (
    <Paper withBorder p={8} radius="md" style={{ borderLeft: `4px solid ${s.color}` }}>
      <Group justify="space-between" wrap="nowrap" gap={4}>
        <Text size="sm" fw={600} truncate>
          {n ? `${n}. ` : ''}
          {s.name}
        </Text>
        <Group gap={2} wrap="nowrap">
          {onUp !== undefined ? (
            <>
              <ActionIcon size="sm" variant="subtle" color="gray" disabled={!onUp} onClick={onUp ?? undefined} aria-label="Move up">
                <IconArrowUp size={14} />
              </ActionIcon>
              <ActionIcon size="sm" variant="subtle" color="gray" disabled={!onDown} onClick={onDown ?? undefined} aria-label="Move down">
                <IconArrowDown size={14} />
              </ActionIcon>
            </>
          ) : null}
          <ActionIcon size="sm" variant="subtle" color="red" aria-label="Remove signer" onClick={onRemove}>
            <IconTrash size={14} />
          </ActionIcon>
        </Group>
      </Group>
    </Paper>
  );
}

