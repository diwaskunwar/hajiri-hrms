import {
  Alert,
  Box,
  Button,
  Checkbox,
  Divider,
  Group,
  Modal,
  Paper,
  PasswordInput,
  Progress,
  ScrollArea,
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
  IconLock,
  IconNote,
  IconPaperclip,
  IconSignature,
} from '@tabler/icons-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { nptDateOf } from '../../api/documents';
import { esign, SIGNER_COLORS, STATUS } from '../../api/esign';
import { useAuth } from '../../auth/AuthProvider';
import { fmtDate, todayNpt } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';
import { PageBox, PdfPages } from './PdfPages';
import { initialsOf, SignaturePad, typedPng } from './SignaturePad';
import { FIELD_TYPES, fieldName, fillable, FitWindow, isRequired, kindOf } from './fields';

const ICON = { size: 16, stroke: 1.6 };
const CONSENT =
  'I have read this document and agree to sign it electronically. My electronic signature is as binding as my handwritten signature.';
const INK = { color: '#111827', fontFamily: 'Helvetica, Arial, sans-serif' };

/** What a field is called to the signer (the name field keeps "Full name"). */
const labelFor = (f) => (kindOf(f) === 'name' ? 'Full name' : fieldName(f));
/** A stored value as text: an attachment is {file, name}. */
const asText = (v) => (v && typeof v === 'object' ? `Attached: ${v.name}` : (v ?? ''));
/** Files up to 3 MB (sent one at a time, before signing). */
const ATTACH_MAX = 3 * 1024 * 1024;

/**
 * Signing one document: the PDF with my fields on it and a panel that walks me through them. My signature is
 * adopted once and fills every signature box; initials are made from my name (I can draw them instead); name,
 * email and date are filled in for me. Others' fields show who fills them, and what they entered once they signed.
 * Finishing asks for consent and my password.
 */
export function SignDocument({ id, onClose, onDone }) {
  const { user } = useAuth();
  const q = useQuery(() => esign.get(id), [id]);
  const r = q.data?.request;
  const me = r?.me;
  const canSign = !!me?.myTurn;

  const all = useMemo(() => (me?.placements ?? []).map((p, index) => ({ ...p, kind: kindOf(p), index })), [me]);
  // Notes are for reading; the rest are filled in.
  const fields = useMemo(() => all.filter(fillable), [all]);
  const notes = useMemo(() => all.filter((f) => !fillable(f)), [all]);
  const [files, setFiles] = useState({}); // index -> {fileId, name} for attachment fields
  const [uploading, setUploading] = useState(null);
  const filePick = useRef(null);
  const [pickFor, setPickFor] = useState(null);
  const needsInitials = fields.some((f) => f.kind === 'initials');
  // People who only fill in have no signature box and finish without one.
  const needsSignature = fields.some((f) => f.kind === 'signature');
  const [values, setValues] = useState({});
  const [signature, setSignature] = useState(null);
  const [initials, setInitials] = useState(null);
  const [fromSaved, setFromSaved] = useState(false);
  const [remember, setRemember] = useState(true);
  const saved = useQuery(() => esign.mySignature(), []);
  const [adopting, setAdopting] = useState(null); // 'signature' | 'initials'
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

  // Initials typed for me from my name, in a handwriting style; I can draw my own instead.
  useEffect(() => {
    if (!canSign || !needsInitials || initials || !me?.name) return;
    let gone = false;
    typedPng(initialsOf(me.name)).then((png) => !gone && setInitials(png));
    return () => {
      gone = true;
    };
  }, [canSign, needsInitials, me?.name]); // eslint-disable-line react-hooks/exhaustive-deps

  // Fill in name, email and date once the request has loaded; the signer can change them.
  useEffect(() => {
    if (!me) return;
    setValues((v) => {
      const next = { ...v };
      for (const f of fields) {
        if (next[f.index] !== undefined || FIELD_TYPES[f.kind].image) continue;
        next[f.index] =
          f.kind === 'name'
            ? me.name
            : f.kind === 'email'
              ? (me.email ?? '')
              : f.kind === 'date'
                ? fmtDate(todayNpt())
                : f.kind === 'company'
                  ? (me.facts?.company ?? '')
                  : f.kind === 'title'
                    ? (me.facts?.jobTitle ?? '')
                    : '';
      }
      return next;
    });
    if (!me.viewedAt && r?.status === 'sent') esign.viewed(id).catch(() => undefined);
  }, [me, fields, id, r?.status]);

  const done = (f) =>
    f.kind === 'signature'
      ? !!signature
      : f.kind === 'initials'
        ? !!initials
        : f.kind === 'checkbox'
          ? values[f.index] === 'true'
          : f.kind === 'attachment'
            ? !!files[f.index]
            : !!(values[f.index] ?? '').trim();

  // Attachment: pick a file, and it is sent straight away (one at a time, so large files fit).
  const pickFile = (f) => {
    setPickFor(f.index);
    filePick.current?.click();
  };
  const upload = async (file) => {
    const index = pickFor;
    if (!file || index === null) return;
    if (file.size > ATTACH_MAX) return toast.err(new Error('Use a file under 3 MB (a PDF, JPEG or PNG).'));
    setUploading(index);
    try {
      const dataUrl = await new Promise((ok, bad) => {
        const rd = new FileReader();
        rd.onload = () => ok(String(rd.result));
        rd.onerror = bad;
        rd.readAsDataURL(file);
      });
      const res = await esign.addAttachment(id, { index, filename: file.name, dataUrl });
      setFiles((x) => ({ ...x, [index]: { fileId: res.fileId, name: res.name } }));
      toast.ok(`${res.name} added.`);
    } catch (e) {
      toast.err(e);
    } finally {
      setUploading(null);
    }
  };
  const required = fields.filter(isRequired);
  const todo = required.filter((f) => !done(f));
  const completed = required.length - todo.length;

  const openAdopt = (what) => {
    setDraft(null);
    setRemember(what === 'signature' && !saved.data?.signature);
    setAdopting(what);
  };

  const goTo = (f) => {
    if (!f) return;
    setFocus(f.index);
    const el = document.getElementById(`esign-field-${f.index}`);
    el?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    if (f.kind === 'signature' && !signature) setTimeout(() => openAdopt('signature'), 350);
    else if (f.kind === 'initials' && !initials) setTimeout(() => openAdopt('initials'), 350);
    else if (f.kind === 'attachment' && !files[f.index]) setTimeout(() => pickFile(f), 350);
    else setTimeout(() => el?.querySelector('input,select,button')?.focus(), 350);
  };

  const sign = async () => {
    setBusy(true);
    try {
      const res = await esign.sign(id, {
        signature: needsSignature ? signature : null,
        initials: needsInitials ? initials : null,
        consent,
        password,
        values: fields
          .filter((f) => !FIELD_TYPES[f.kind].image)
          .map((f) => ({
            index: f.index,
            value:
              f.kind === 'checkbox'
                ? values[f.index] === 'true'
                  ? 'true'
                  : ''
                : f.kind === 'attachment'
                  ? (files[f.index]?.fileId ?? '')
                  : (values[f.index] ?? '').trim(),
          })),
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
  const signedValue = (f) => {
    if (me?.status !== 'signed') return '';
    const v = (me.fieldValues ?? [])[f.index];
    if (v) return f.kind === 'checkbox' ? '✓' : asText(v);
    if (f.kind === 'name') return me.name;
    if (f.kind === 'date' && me.signedAt) return fmtDate(nptDateOf(me.signedAt));
    return '';
  };

  const overlay = (page) => {
    if (!r || r.status === 'completed') return null;
    const boxes = [];
    // Others' fields: who fills them; once they signed, what they entered (locked).
    r.signers.forEach((s, si) => {
      if (s.id === me?.id) return;
      s.placements.forEach((b, bi) => {
        if (b.page !== page) return;
        const signedIt = s.status === 'signed';
        const k = kindOf(b);
        const v = signedIt ? (s.fieldValues ?? [])[bi] : null;
        const text = signedIt
          ? k === 'signature'
            ? `✓ Signed by ${s.name}`
            : k === 'initials'
              ? `✓ ${initialsOf(s.name)}`
              : k === 'checkbox'
                ? (v ? '✓' : '')
                : asText(v)
          : k === 'signature'
            ? `${s.name} signs here`
            : k === 'note'
              ? `Note for ${s.name}`
              : `${s.name}: ${fieldName(b)}`;
        boxes.push(
          <PageBox key={`o-${si}-${bi}`} box={b} color={signedIt ? '#2b8a3e' : '#9aa2ad'} dashed={!signedIt} label={s.name}>
            <span style={{ fontSize: 11, fontWeight: 600, padding: '0 4px', color: signedIt ? '#2b8a3e' : '#868e96', whiteSpace: 'nowrap' }}>
              {text}
            </span>
          </PageBox>,
        );
      });
    });
    if (!me) return boxes;
    for (const n of notes) {
      if (n.page !== page || !canSign) continue;
      boxes.push(
        <PageBox key={`n-${n.index}`} box={n} color="#e0a800" label="Note">
          <span style={{ display: 'flex', gap: 4, alignItems: 'flex-start', fontSize: 11, lineHeight: 1.25, padding: '2px 4px', color: '#7a5b00', overflow: 'hidden' }}>
            <IconNote size={12} style={{ flex: 'none', marginTop: 1 }} />
            <span>{n.note}</span>
          </span>
        </PageBox>,
      );
    }
    for (const f of fields) {
      if (f.page !== page) continue;
      const label = labelFor(f);
      const ok = done(f) || !isRequired(f);
      const common = {
        id: `esign-field-${f.index}`,
        box: f,
        highlight: focus === f.index,
        label,
      };
      if (f.kind === 'signature' || f.kind === 'initials') {
        const img = canSign ? (f.kind === 'signature' ? signature : initials) : f.kind === 'signature' ? me.signatureImage : me.initialsImage;
        boxes.push(
          <PageBox key={f.index} {...common} color={canSign && !img ? '#e8590c' : color} onClick={canSign ? () => openAdopt(f.kind) : undefined}>
            {img ? (
              <img
                src={img}
                alt={f.kind === 'signature' ? 'Your signature' : 'Your initials'}
                style={{ maxWidth: '100%', maxHeight: '100%', margin: 'auto', display: 'block' }}
              />
            ) : canSign ? (
              <Group gap={4} wrap="nowrap" px={6} style={{ color: '#e8590c', fontSize: 12, fontWeight: 700 }}>
                <IconSignature size={14} /> {f.kind === 'signature' ? 'Click to sign' : 'Initials'}
              </Group>
            ) : null}
          </PageBox>,
        );
      } else if (f.kind === 'checkbox') {
        const on = canSign ? values[f.index] === 'true' : !!signedValue(f);
        boxes.push(
          <PageBox
            key={f.index}
            {...common}
            color={ok ? color : '#e8590c'}
            onClick={canSign ? () => setValues((x) => ({ ...x, [f.index]: on ? '' : 'true' })) : undefined}
          >
            <span
              role="checkbox"
              aria-checked={on}
              aria-label={label}
              style={{ width: '100%', height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 14, fontWeight: 700, ...INK }}
            >
              {on ? '✓' : ''}
            </span>
          </PageBox>,
        );
      } else if (f.kind === 'radio' && canSign) {
        boxes.push(
          <PageBox key={f.index} {...common} color={ok ? color : '#e8590c'}>
            <span role="radiogroup" aria-label={label} style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center', padding: '0 4px', fontSize: 12, ...INK }}>
              {(f.options ?? []).map((o) => (
                <label key={o} style={{ display: 'inline-flex', alignItems: 'center', gap: 3, cursor: 'pointer', whiteSpace: 'nowrap' }}>
                  <input
                    type="radio"
                    name={`esign-radio-${f.index}`}
                    checked={values[f.index] === o}
                    onFocus={() => setFocus(f.index)}
                    onChange={() => setValues((x) => ({ ...x, [f.index]: o }))}
                    style={{ margin: 0 }}
                  />
                  {o}
                </label>
              ))}
            </span>
          </PageBox>,
        );
      } else if (f.kind === 'attachment' && canSign) {
        const got = files[f.index];
        boxes.push(
          <PageBox key={f.index} {...common} color={ok ? color : '#e8590c'}>
            <button
              type="button"
              onClick={() => pickFile(f)}
              disabled={uploading === f.index}
              aria-label={got ? `Change file for ${label}` : `Add file: ${label}`}
              style={{ all: 'unset', cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 4, padding: '0 4px', width: '100%', fontSize: 12, fontWeight: 600, color: got ? '#2b8a3e' : ok ? color : '#e8590c', overflow: 'hidden', whiteSpace: 'nowrap' }}
            >
              <IconPaperclip size={13} style={{ flex: 'none' }} />
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>
                {uploading === f.index ? 'Adding…' : got ? got.name : `Add ${label}${isRequired(f) ? ' *' : ''}`}
              </span>
            </button>
          </PageBox>,
        );
      } else if (f.kind === 'select' && canSign) {
        boxes.push(
          <PageBox key={f.index} {...common} color={ok ? color : '#e8590c'}>
            <select
              aria-label={label}
              value={values[f.index] ?? ''}
              onFocus={() => setFocus(f.index)}
              onChange={(e) => {
                const v = e.currentTarget.value;
                setValues((x) => ({ ...x, [f.index]: v }));
              }}
              style={{ width: '100%', height: '100%', border: 'none', background: 'transparent', fontSize: 13, ...INK }}
            >
              <option value="">{label}…</option>
              {(f.options ?? []).map((o) => (
                <option key={o} value={o}>
                  {o}
                </option>
              ))}
            </select>
          </PageBox>,
        );
      } else {
        boxes.push(
          <PageBox key={f.index} {...common} color={ok ? color : '#e8590c'}>
            {canSign ? (
              <input
                aria-label={label}
                value={values[f.index] ?? ''}
                placeholder={label + (isRequired(f) ? ' *' : '')}
                maxLength={200}
                inputMode={f.kind === 'number' ? 'decimal' : f.kind === 'email' ? 'email' : undefined}
                onFocus={() => setFocus(f.index)}
                onChange={(e) => {
                  const v = e.currentTarget.value;
                  setValues((x) => ({ ...x, [f.index]: v }));
                }}
                style={{ width: '100%', height: '100%', border: 'none', outline: 'none', background: 'transparent', padding: '0 4px', fontSize: 13, ...INK }}
              />
            ) : (
              <span style={{ fontSize: 13, padding: '0 4px', ...INK }}>{signedValue(f) || <span style={{ fontSize: 11, color }}>{label}</span>}</span>
            )}
          </PageBox>,
        );
      }
    }
    return boxes;
  };

  const next = todo[0];
  const nextLabel = !next
    ? null
    : next.kind === 'signature'
      ? 'Adopt your signature'
      : next.kind === 'initials'
        ? 'Add your initials'
        : next.kind === 'attachment'
          ? `Add: ${labelFor(next)}`
          : `Next: ${labelFor(next)}`;

  return (
    <Modal
      opened
      onClose={busy ? () => undefined : onClose}
      fullScreen
      scrollAreaComponent={FitWindow}
      classNames={{ body: 'hj-sw-body', content: 'hj-sw-content' }}
      title={<Text fw={700}>{r?.title ?? 'Document'}</Text>}
    >
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      {r ? (
        <div className="hj-sd">
          <ScrollArea className="hj-sd-doc" type="auto">
            <div style={{ padding: 12 }}>
              <PdfPages url={r.status === 'completed' ? esign.signedUrl(id) : esign.originalUrl(id)} overlay={overlay} />
              {fields.some((f) => f.page === -1) && r.status !== 'completed' ? (
                <Text size="xs" c="dimmed" ta="center" mt="xs">
                  Some of your fields go on the signing certificate page added at the end.
                </Text>
              ) : null}
            </div>
          </ScrollArea>
          <ScrollArea className="hj-sd-side" type="auto">
            <Stack gap="sm" p="xs">
              {r.message ? (
                <Alert variant="light" color="blue" title="Message from HR">
                  <Text size="sm" style={{ whiteSpace: 'pre-wrap' }}>
                    {r.message}
                  </Text>
                </Alert>
              ) : null}

              {canSign && notes.length ? (
                <Alert variant="light" color="yellow" icon={<IconNote {...ICON} />} title={notes.length > 1 ? 'Notes for you' : 'A note for you'}>
                  <Stack gap={4}>
                    {notes.map((n) => (
                      <Text key={n.index} size="sm" style={{ whiteSpace: 'pre-wrap' }}>
                        {n.note}
                      </Text>
                    ))}
                  </Stack>
                </Alert>
              ) : null}
              <input
                ref={filePick}
                type="file"
                hidden
                accept="application/pdf,image/jpeg,image/png"
                onChange={(e) => {
                  upload(e.currentTarget.files?.[0]);
                  e.currentTarget.value = '';
                }}
              />
              {canSign ? (
                <Paper withBorder radius="md" p="md">
                  <Stack gap="sm">
                    <Group justify="space-between">
                      <Text fw={700}>Your fields</Text>
                      <Text size="sm" c="dimmed">
                        {completed} of {required.length} done
                      </Text>
                    </Group>
                    <Progress value={required.length ? (100 * completed) / required.length : 100} color={todo.length ? 'blue' : 'green'} />
                    {next ? (
                      <Button rightSection={<IconArrowRight {...ICON} />} onClick={() => goTo(next)}>
                        {nextLabel}
                      </Button>
                    ) : (
                      <Button color="green" leftSection={<IconLock {...ICON} />} onClick={() => setFinishing(true)}>
                        Finish and sign
                      </Button>
                    )}
                    <Stack gap={4}>
                      {fields.map((f) => (
                        <Group key={f.index} gap={8} wrap="nowrap" style={{ cursor: 'pointer' }} onClick={() => goTo(f)}>
                          <ThemeIcon size={20} radius="xl" variant="light" color={done(f) ? 'green' : isRequired(f) ? 'orange' : 'gray'}>
                            {done(f) ? <IconCircleCheck size={14} /> : <IconCircleDashed size={14} />}
                          </ThemeIcon>
                          <Text size="sm" style={{ flex: 1 }} truncate>
                            {labelFor(f)}
                            {!isRequired(f) ? ' (optional)' : ''}
                            {f.kind === 'attachment' && files[f.index] ? `: ${files[f.index].name}` : ''}
                          </Text>
                          <Text size="xs" c="dimmed">
                            {f.page === -1 ? 'certificate' : `p. ${f.page + 1}`}
                          </Text>
                        </Group>
                      ))}
                    </Stack>
                    {signature ? (
                      <Adopted label={fromSaved ? 'Your saved signature' : 'Your signature'} src={signature} onChange={() => openAdopt('signature')} />
                    ) : null}
                    {needsInitials && initials ? (
                      <Adopted label="Your initials" src={initials} onChange={() => openAdopt('initials')} small />
                    ) : null}
                    <Divider />
                    <Group justify="space-between">
                      <Button component="a" href={esign.originalUrl(id, true)} variant="subtle" size="xs" leftSection={<IconDownload {...ICON} />}>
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
                      {me?.role === 'view'
                        ? r.status === 'completed'
                          ? 'Your copy is ready.'
                          : 'You get a copy of this document. You will be told when everyone has finished.'
                        : me?.status === 'signed'
                        ? `You ${me.role === 'fill' ? 'filled this in' : 'signed'} on ${fmtDate(nptDateOf(me.signedAt))}.`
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
          </ScrollArea>
        </div>
      ) : null}

      <Modal
        opened={!!adopting}
        onClose={() => setAdopting(null)}
        title={<Text fw={700}>{adopting === 'initials' ? 'Adopt your initials' : 'Adopt your signature'}</Text>}
        size="lg"
        centered
      >
        <Stack>
          {adopting === 'initials' ? (
            <SignaturePad defaultName={initialsOf(me?.name ?? '')} onChange={setDraft} initial="type" nameLabel="Your initials" />
          ) : (
            <SignaturePad defaultName={user?.name ?? me?.name ?? ''} onChange={setDraft} />
          )}
          <Text size="xs" c="dimmed">
            {adopting === 'initials' ? 'These initials go in every initials box for you.' : 'This signature goes in every signature box for you on this document.'}
          </Text>
          {adopting === 'signature' ? (
            <Checkbox
              checked={remember}
              onChange={(e) => setRemember(e.currentTarget.checked)}
              label={saved.data?.signature ? 'Also replace my saved signature with this one' : 'Save as my signature for future documents'}
            />
          ) : null}
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setAdopting(null)}>
              Cancel
            </Button>
            <Button
              disabled={!draft}
              onClick={() => {
                const what = adopting;
                setAdopting(null);
                if (what === 'initials') {
                  setInitials(draft);
                } else {
                  setSignature(draft);
                  setFromSaved(false);
                  if (remember) {
                    esign
                      .saveMySignature(draft)
                      .then((res) => {
                        saved.setData(res);
                        setFromSaved(true);
                        toast.ok('Saved as your signature for future documents.');
                      })
                      .catch((e) => toast.err(e));
                  }
                }
                const after = fields.find((f) => f.kind !== what && isRequired(f) && !done(f) && !FIELD_TYPES[f.kind].image);
                if (after) setTimeout(() => goTo(after), 200);
              }}
            >
              {adopting === 'initials' ? 'Adopt initials' : 'Adopt signature'}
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
              if (e.key === 'Enter' && consent && password && (signature || !needsSignature) && !todo.length) sign();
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
              disabled={!consent || !password || (needsSignature && !signature) || todo.length > 0}
              leftSection={<IconSignature {...ICON} />}
            >
              {needsSignature ? 'Sign document' : 'Send my answers'}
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

function Adopted({ label, src, onChange, small }) {
  return (
    <Box>
      <Text size="xs" c="dimmed" mb={4}>
        {label}
      </Text>
      <Group justify="space-between" wrap="nowrap">
        <Box style={{ background: '#fff', border: '1px solid var(--mantine-color-gray-3)', borderRadius: 6, padding: 4, flex: 1 }}>
          <img src={src} alt={label} style={{ maxHeight: small ? 36 : 54, maxWidth: '100%', display: 'block' }} />
        </Box>
        <Button size="compact-xs" variant="subtle" onClick={onChange}>
          Change
        </Button>
      </Group>
    </Box>
  );
}
