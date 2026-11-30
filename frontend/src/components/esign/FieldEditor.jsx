import {
  ActionIcon,
  Badge,
  Button,
  FileButton,
  Group,
  Kbd,
  Paper,
  ScrollArea,
  SimpleGrid,
  Stack,
  Switch,
  Text,
  Textarea,
  TextInput,
  Tooltip,
  UnstyledButton,
} from '@mantine/core';
import { IconBookmark, IconBookmarkPlus, IconCopy, IconFiles, IconPhoto, IconTrash, IconX } from '@tabler/icons-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { esign } from '../../api/esign';
import { toast } from '../../lib/toast';
import { EditableBox, PdfPages } from './PdfPages';
import { asSavedField, FIELD_GROUPS, FIELD_TYPES, fieldName, kindOf, newBox, TYPES_FOR } from './fields';

/** Boxes per person on one document (the server allows the same). */
export const MAX_FIELDS = 200;

const typing = (el) => el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));

/**
 * Place fields on the PDF for each signer (step 3 of sending).
 * roles: [{key, name, color, placements}]; onChangeRole(index, fn) updates one role's placements.
 *
 * Pick who new fields go to, then drag a field type onto the page, or click a type and click the page. Click a field
 * to change it on the right; drag to move, pull the corner to resize. Keys (never while typing): Delete removes,
 * arrows nudge (Shift: more), Ctrl/⌘ D duplicates, Ctrl/⌘ C and V copy and paste, Esc lets go.
 */
export function FieldEditor({ url, roles, active, setActive, onChangeRole }) {
  // What a click on the page places: a field type, or 'saved:<n>' (one of the company's saved fields).
  const [armed, setArmed] = useState('signature');
  const [savedList, setSavedList] = useState([]);
  useEffect(() => {
    esign
      .savedFields()
      .then((r) => setSavedList(r.fields ?? []))
      .catch(() => setSavedList([]));
  }, []);
  const savedOf = (key) => (typeof key === 'string' && key.startsWith('saved:') ? savedList[Number(key.slice(6))] : null);
  const kindOfKey = (key) => savedOf(key)?.kind ?? key;
  const saveField = async (box, name) => {
    const next = [...savedList.filter((f) => f.name !== name.trim()), asSavedField(box, name)];
    try {
      const r = await esign.saveFields(next);
      setSavedList(r.fields);
      toast.ok(`Saved as "${name.trim()}". Find it under Saved fields.`);
    } catch (e) {
      toast.err(e);
    }
  };
  const forgetField = async (i) => {
    try {
      const r = await esign.saveFields(savedList.filter((_, j) => j !== i));
      setSavedList(r.fields);
      if (armed === `saved:${i}`) setArmed('signature');
    } catch (e) {
      toast.err(e);
    }
  };
  const [selected, setSelected] = useState(null); // [roleIndex, boxIndex]
  const [pages, setPages] = useState(0);
  const clip = useRef(null);
  const role = roles[active];
  const sel = selected ? roles[selected[0]]?.placements[selected[1]] : null;
  const allowed = TYPES_FOR[role?.me ? 'me' : 'person'];
  // A type the chosen person cannot have (e.g. a signature for "Me") falls back to their first one.
  useEffect(() => {
    if (role && !allowed.includes(kindOfKey(armed))) setArmed(allowed[0]);
  }, [active]); // eslint-disable-line react-hooks/exhaustive-deps

  const add = useCallback(
    (ri, box) => {
      const r = roles[ri];
      if (!r) return;
      if (r.placements.length >= MAX_FIELDS) return;
      onChangeRole(ri, (s) => ({ ...s, placements: [...s.placements, box] }));
      setSelected([ri, r.placements.length]);
    },
    [roles, onChangeRole],
  );

  const place = (page, fx, fy, key = armed) => {
    const kind = kindOfKey(key);
    if (!role || !kind || !allowed.includes(kind)) return;
    const box = newBox(kind, page, fx, fy, savedOf(key));
    if (role.me) box.value = kind === 'name' ? '' : kind === 'checkbox' ? 'true' : '';
    add(active, box);
  };

  const change = useCallback(
    (ri, bi, box) => onChangeRole(ri, (s) => ({ ...s, placements: s.placements.map((b, j) => (j === bi ? box : b)) })),
    [onChangeRole],
  );
  const remove = useCallback(
    (ri, bi) => {
      onChangeRole(ri, (s) => ({ ...s, placements: s.placements.filter((_, j) => j !== bi) }));
      setSelected(null);
    },
    [onChangeRole],
  );
  const duplicate = useCallback(
    (ri, bi) => {
      const b = roles[ri].placements[bi];
      add(ri, { ...b, x: Math.min(b.x + 0.02, 1 - b.w), y: Math.min(b.y + 0.02, 1 - b.h) });
    },
    [roles, add],
  );
  const everyPage = (ri, bi) => {
    const b = roles[ri].placements[bi];
    const have = new Set(roles[ri].placements.filter((p) => kindOf(p) === kindOf(b) && Math.abs(p.x - b.x) < 0.01 && Math.abs(p.y - b.y) < 0.01).map((p) => p.page));
    const extra = [];
    for (let p = 0; p < pages; p++) if (!have.has(p)) extra.push({ ...b, page: p });
    const room = MAX_FIELDS - roles[ri].placements.length;
    onChangeRole(ri, (s) => ({ ...s, placements: [...s.placements, ...extra.slice(0, room)] }));
  };
  const moveTo = (ri, bi, to) => {
    const src = roles[ri].placements[bi];
    const toMe = !!roles[to].me;
    if (!TYPES_FOR[toMe ? 'me' : 'person'].includes(kindOf(src)))
      return toast.err(new Error(toMe ? 'You can fill text, dates, names, ticks and pictures yourself, not signatures.' : 'Only you can add a picture.'));
    const { value, ...rest } = src;
    const b = toMe ? { ...rest, value: value ?? '' } : rest;
    remove(ri, bi);
    onChangeRole(to, (s) => ({ ...s, placements: [...s.placements, b] }));
    setActive(to);
    setSelected([to, roles[to].placements.length]);
  };

  // Keyboard, only when nobody is typing and no other dialog is open on top.
  useEffect(() => {
    const onKey = (e) => {
      if (typing(document.activeElement)) return;
      if (document.querySelectorAll('[role="dialog"]').length > 1) return;
      const mod = e.metaKey || e.ctrlKey;
      if (e.key === 'Escape') {
        setSelected(null);
        return;
      }
      if (mod && e.key.toLowerCase() === 'v' && clip.current) {
        e.preventDefault();
        const b = clip.current;
        add(active, { ...b, x: Math.min(b.x + 0.02, 1 - b.w), y: Math.min(b.y + 0.02, 1 - b.h) });
        return;
      }
      if (!selected || !sel) return;
      const [ri, bi] = selected;
      if (e.key === 'Delete' || e.key === 'Backspace') {
        e.preventDefault();
        remove(ri, bi);
      } else if (mod && e.key.toLowerCase() === 'd') {
        e.preventDefault();
        duplicate(ri, bi);
      } else if (mod && e.key.toLowerCase() === 'c') {
        clip.current = { ...sel };
      } else if (e.key.startsWith('Arrow')) {
        e.preventDefault();
        const step = e.shiftKey ? 0.01 : 0.002;
        const dx = e.key === 'ArrowLeft' ? -step : e.key === 'ArrowRight' ? step : 0;
        const dy = e.key === 'ArrowUp' ? -step : e.key === 'ArrowDown' ? step : 0;
        change(ri, bi, { ...sel, x: Math.min(Math.max(sel.x + dx, 0), 1 - sel.w), y: Math.min(Math.max(sel.y + dy, 0), 1 - sel.h) });
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selected, sel, active, add, remove, duplicate, change]);

  const jump = (ri, bi) => {
    setActive(ri);
    setSelected([ri, bi]);
    document.getElementById(`edit-field-${ri}-${bi}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  };

  return (
    <div className="hj-fe">
      {/* Left: who new fields go to, and the field types. */}
      <ScrollArea className="hj-fe-side" type="auto">
        <Stack gap="md" p="xs">
          <div>
            <Text size="xs" fw={700} c="dimmed" tt="uppercase" mb={6}>
              New fields go to
            </Text>
            <Stack gap={6}>
              {roles.map((r, i) => (
                <UnstyledButton
                  key={r.key}
                  onClick={() => {
                    setActive(i);
                    setSelected(null);
                  }}
                  className="hj-fe-role"
                  data-active={i === active || undefined}
                  style={{ '--c': r.color }}
                  aria-pressed={i === active}
                >
                  <span className="hj-fe-dot" />
                  <Text size="sm" fw={600} truncate style={{ flex: 1 }}>
                    {r.name}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {r.placements.length}
                  </Text>
                </UnstyledButton>
              ))}
            </Stack>
          </div>
          {FIELD_GROUPS.map((g) => {
            const types = Object.entries(FIELD_TYPES).filter(([k, f]) => f.group === g.key && allowed.includes(k));
            if (!types.length) return null;
            return (
              <div key={g.key}>
                <Text size="xs" fw={700} c="dimmed" tt="uppercase" mb={6}>
                  {g.label}
                </Text>
                <SimpleGrid cols={2} spacing={6}>
                  {types.map(([k, f]) => (
                    <PaletteItem
                      key={k}
                      id={k}
                      icon={f.icon}
                      label={f.label}
                      hint={f.hint}
                      color={role?.color}
                      active={armed === k}
                      onArm={() => {
                        setArmed(k);
                        setSelected(null);
                      }}
                    />
                  ))}
                </SimpleGrid>
              </div>
            );
          })}
          {!role?.me && savedList.length ? (
            <div>
              <Text size="xs" fw={700} c="dimmed" tt="uppercase" mb={6}>
                Saved fields
              </Text>
              <Stack gap={6}>
                {savedList.map((f, i) =>
                  allowed.includes(f.kind) ? (
                    <Group key={`${f.name}-${i}`} gap={4} wrap="nowrap">
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <PaletteItem
                          id={`saved:${i}`}
                          icon={FIELD_TYPES[f.kind]?.icon ?? IconBookmark}
                          label={f.name}
                          hint={`${FIELD_TYPES[f.kind]?.label}: ${f.label || f.note || f.name}`}
                          color={role?.color}
                          active={armed === `saved:${i}`}
                          onArm={() => {
                            setArmed(`saved:${i}`);
                            setSelected(null);
                          }}
                        />
                      </div>
                      <ActionIcon size="sm" variant="subtle" color="gray" aria-label={`Forget saved field ${f.name}`} onClick={() => forgetField(i)}>
                        <IconX size={12} />
                      </ActionIcon>
                    </Group>
                  ) : null,
                )}
              </Stack>
            </div>
          ) : null}
          <Text size="xs" c="dimmed">
            {role
              ? `Click the page to place “${savedOf(armed)?.name ?? FIELD_TYPES[kindOfKey(armed)]?.label}” for ${role.name}, or drag a field onto it.`
              : 'Add a signer first.'}
          </Text>
          <Stack gap={4}>
            {[
              ['Del', 'remove'],
              ['Arrows', 'nudge (Shift: more)'],
              ['Ctrl D', 'duplicate'],
              ['Ctrl C / V', 'copy and paste'],
            ].map(([k, v]) => (
              <Group key={k} gap={6} wrap="nowrap">
                <Kbd size="xs">{k}</Kbd>
                <Text size="xs" c="dimmed">
                  {v}
                </Text>
              </Group>
            ))}
          </Stack>
        </Stack>
      </ScrollArea>

      {/* Middle: the document. */}
      <ScrollArea className="hj-fe-doc" type="auto">
        <div style={{ padding: 12 }}>
          <PdfPages
            url={url}
            onLoaded={setPages}
            onPageClick={(page, fx, fy) => {
              if (selected) setSelected(null);
              else place(page, fx, fy);
            }}
            onPageDrop={(page, fx, fy, kind) => place(page, fx, fy, kind)}
            overlay={(page) =>
              roles.flatMap((r, ri) =>
                r.placements.map((b, bi) =>
                  b.page === page ? (
                    <EditableBox
                      key={`${ri}-${bi}`}
                      id={`edit-field-${ri}-${bi}`}
                      box={b}
                      color={r.color}
                      icon={FIELD_TYPES[kindOf(b)]?.icon}
                      label={kindOf(b) === 'note' && !r.me ? b.note || 'Note: write it on the right' : r.me ? `${fieldName(b)}${b.value && kindOf(b) !== 'image' && kindOf(b) !== 'checkbox' ? `: ${b.value}` : ''} · Me` : `${fieldName(b)} · ${r.name}`}
                      selected={selected?.[0] === ri && selected?.[1] === bi}
                      onSelect={() => {
                        setActive(ri);
                        setSelected([ri, bi]);
                      }}
                      onChange={(nb) => change(ri, bi, nb)}
                      onRemove={() => remove(ri, bi)}
                    />
                  ) : null,
                ),
              )
            }
          />
        </div>
      </ScrollArea>

      {/* Right: the chosen field's settings, or every field by signer. */}
      <ScrollArea className="hj-fe-side" type="auto" data-open={sel ? true : undefined}>
        <Stack gap="sm" p="xs">
          {sel ? (
            <FieldSettings
              box={sel}
              roles={roles}
              roleIndex={selected[0]}
              onChange={(nb) => change(selected[0], selected[1], nb)}
              onMove={(to) => moveTo(selected[0], selected[1], to)}
              onDuplicate={() => duplicate(selected[0], selected[1])}
              onEveryPage={() => everyPage(selected[0], selected[1])}
              onRemove={() => remove(selected[0], selected[1])}
              onClose={() => setSelected(null)}
              onSave={(name) => saveField(sel, name)}
              pages={pages}
            />
          ) : (
            <>
              <Text size="xs" fw={700} c="dimmed" tt="uppercase">
                Fields placed
              </Text>
              {roles.map((r, ri) => (
                <Paper key={r.key} withBorder p="xs" radius="md" style={{ borderLeft: `4px solid ${r.color}` }}>
                  <Group justify="space-between" mb={4} wrap="nowrap">
                    <Text size="sm" fw={600} truncate>
                      {r.name}
                    </Text>
                    {r.me ? (
                      <Badge size="xs" variant="light" color="gray">
                        you fill now
                      </Badge>
                    ) : r.role === 'fill' ? (
                      <Badge size="xs" variant="light" color={r.placements.length ? 'blue' : 'orange'}>
                        fills in
                      </Badge>
                    ) : r.placements.some((b) => kindOf(b) === 'signature') ? (
                      <Badge size="xs" variant="light" color="green">
                        signs
                      </Badge>
                    ) : (
                      <Badge size="xs" variant="light" color="orange">
                        no signature yet
                      </Badge>
                    )}
                  </Group>
                  {r.placements.length ? (
                    <Stack gap={2}>
                      {r.placements.map((b, bi) => (
                        <UnstyledButton key={bi} onClick={() => jump(ri, bi)} className="hj-fe-item">
                          <Text size="xs" truncate style={{ flex: 1 }}>
                            {fieldName(b)}
                          </Text>
                          <Text size="xs" c="dimmed">
                            {b.page === -1 ? 'certificate' : `p. ${b.page + 1}`}
                          </Text>
                        </UnstyledButton>
                      ))}
                    </Stack>
                  ) : (
                    <Text size="xs" c="dimmed">
                      No fields yet.
                    </Text>
                  )}
                </Paper>
              ))}
            </>
          )}
        </Stack>
      </ScrollArea>
    </div>
  );
}

/** One field type (or saved field) in the palette: drag it onto the page, or click it and then click the page. */
function PaletteItem({ id, icon: Icon, label, hint, color, active, onArm }) {
  return (
    <Tooltip label={`${hint}. Drag onto the page, or pick and click.`} openDelay={500}>
      <UnstyledButton
        draggable
        onDragStart={(e) => {
          e.dataTransfer.setData('application/x-hajiri-field', id);
          e.dataTransfer.effectAllowed = 'copy';
          onArm();
        }}
        onClick={onArm}
        className="hj-fe-type"
        data-active={active || undefined}
        style={{ '--c': color ?? 'var(--hj-hydro)', width: '100%' }}
        aria-pressed={active}
      >
        <Icon size={16} stroke={1.7} style={{ flex: 'none' }} />
        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{label}</span>
      </UnstyledButton>
    </Tooltip>
  );
}

function FieldSettings({ box, roles, roleIndex, onChange, onMove, onDuplicate, onEveryPage, onRemove, onClose, onSave, pages }) {
  const kind = kindOf(box);
  const t = FIELD_TYPES[kind];
  const [saveAs, setSaveAs] = useState(null);

  return (
    <Stack gap="sm">
      <Group justify="space-between" wrap="nowrap">
        <Text fw={700}>{t.label}</Text>
        <ActionIcon variant="subtle" color="gray" onClick={onClose} aria-label="Close field settings">
          <IconX size={16} />
        </ActionIcon>
      </Group>
      <Text size="xs" c="dimmed">
        {t.hint}.
      </Text>
      <div>
        <Text size="sm" fw={500} mb={4}>
          Who fills it
        </Text>
        <Stack gap={4}>
          {roles.map((r, i) => (
            <UnstyledButton
              key={r.key}
              className="hj-fe-role"
              data-active={i === roleIndex || undefined}
              style={{ '--c': r.color }}
              onClick={() => i !== roleIndex && onMove(i)}
            >
              <span className="hj-fe-dot" />
              <Text size="sm" truncate>
                {r.name}
              </Text>
            </UnstyledButton>
          ))}
        </Stack>
      </div>
      {box.value !== undefined ? <MyValue box={box} onChange={onChange} /> : null}
      {t.labelled && box.value === undefined ? (
        <>
          <TextInput
            label="Field label"
            description={
              kind === 'checkbox'
                ? 'What they tick, e.g. "I have read the policy"'
                : kind === 'attachment'
                  ? 'The document to add, e.g. "Citizenship (both sides)"'
                  : kind === 'radio'
                    ? 'The question, e.g. "Preferred shift"'
                    : 'What they see, e.g. "Employee ID"'
            }
            value={box.label ?? ''}
            onChange={(e) => onChange({ ...box, label: e.currentTarget.value })}
            maxLength={60}
            data-autofocus
          />
          <Switch
            label="Required"
            checked={box.required !== false}
            onChange={(e) => onChange({ ...box, required: e.currentTarget.checked })}
          />
        </>
      ) : null}
      {kind === 'note' ? (
        <Textarea
          label="Note to them"
          description="Shown on the page while they fill in; not printed."
          autosize
          minRows={3}
          maxLength={500}
          value={box.note ?? ''}
          onChange={(e) => onChange({ ...box, note: e.currentTarget.value })}
          data-autofocus
        />
      ) : null}
      {t.choices ? (
        <Textarea
          label={kind === 'radio' ? 'Options' : 'Choices'}

          description="One per line, at least two."
          autosize
          minRows={3}
          value={(box.options ?? []).join('\n')}
          onChange={(e) => onChange({ ...box, options: e.currentTarget.value.split('\n') })}
        />
      ) : null}
      <Stack gap={6}>
        <Button variant="default" size="xs" leftSection={<IconCopy size={14} />} onClick={onDuplicate}>
          Duplicate
        </Button>
        {pages > 1 ? (
          <Button variant="default" size="xs" leftSection={<IconFiles size={14} />} onClick={onEveryPage}>
            Copy to every page
          </Button>
        ) : null}
        {box.value === undefined && !t.image ? (
          saveAs === null ? (
            <Button variant="default" size="xs" leftSection={<IconBookmarkPlus size={14} />} onClick={() => setSaveAs(box.label || t.label)}>
              Save to my fields
            </Button>
          ) : (
            <Group gap={6} wrap="nowrap" align="flex-end">
              <TextInput
                size="xs"
                label="Name it"
                style={{ flex: 1 }}
                value={saveAs}
                maxLength={60}
                onChange={(e) => setSaveAs(e.currentTarget.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && saveAs.trim()) {
                    onSave(saveAs);
                    setSaveAs(null);
                  }
                }}
                data-autofocus
              />
              <Button
                size="xs"
                disabled={!saveAs.trim()}
                onClick={() => {
                  onSave(saveAs);
                  setSaveAs(null);
                }}
              >
                Save
              </Button>
            </Group>
          )
        ) : null}
        <Button variant="subtle" color="red" size="xs" leftSection={<IconTrash size={14} />} onClick={onRemove}>
          Remove field
        </Button>
      </Stack>

    </Stack>
  );
}

/** What HR fills in now for their own ("Me") field: text, a date, a tick, or a picture (PNG or JPEG, up to 300 KB). */
function MyValue({ box, onChange }) {
  const kind = kindOf(box);
  if (kind === 'checkbox')
    return <Switch label="Ticked" checked={box.value === 'true'} onChange={(e) => onChange({ ...box, value: e.currentTarget.checked ? 'true' : '' })} />;
  if (kind === 'image')
    return (
      <Stack gap={6}>
        {box.value ? <img src={box.value} alt="Your picture" style={{ maxWidth: '100%', maxHeight: 90, objectFit: 'contain' }} /> : null}
        <FileButton
          accept="image/png,image/jpeg"
          onChange={(file) => {
            if (!file) return;
            if (file.size > 300 * 1024) return toast.err(new Error('Use a picture under 300 KB.'));
            const r = new FileReader();
            r.onload = () => onChange({ ...box, value: String(r.result) });
            r.readAsDataURL(file);
          }}
        >
          {(props) => (
            <Button {...props} size="xs" variant="light" leftSection={<IconPhoto size={14} />}>
              {box.value ? 'Change picture' : 'Add picture'}
            </Button>
          )}
        </FileButton>
      </Stack>
    );
  return (
    <TextInput
      label="Your text"
      description="Printed into the document when it is sent."
      value={box.value ?? ''}
      maxLength={200}
      placeholder={kind === 'date' ? 'e.g. 14 Mangsir 2083' : kind === 'name' ? 'e.g. Suman Thapa' : ''}
      onChange={(e) => onChange({ ...box, value: e.currentTarget.value })}
      data-autofocus
    />
  );
}
