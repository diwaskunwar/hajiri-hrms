import { Alert, Button, Group, Menu, ScrollArea, Select, Stack, Text, Textarea, TextInput } from '@mantine/core';
import { IconBraces, IconSignature } from '@tabler/icons-react';
import { useEffect, useRef, useState } from 'react';
import { documents as docsApi } from '../../api/documents';

/**
 * Step 1 of sending a letter for signing: pick a letter template (appointment, offer, NDA...) and edit its text for
 * this letter. "Insert" adds an employee or company detail ({{employee.name}}, {{salary.gross}}...) or a place to
 * sign ({{sign.employee}}, {{date.employee}}, {{sign.company}}...) where the cursor is. The template itself is not
 * changed (edit templates under Documents → Letter templates).
 * value: {templateId, subject, body}; onChange(next).
 */
export function LetterEditor({ value, onChange }) {
  const [templates, setTemplates] = useState([]);
  const [fields, setFields] = useState([]);
  const [error, setError] = useState(null);
  const area = useRef(null);

  useEffect(() => {
    Promise.all([docsApi.templates(), docsApi.placeholders()])
      .then(([t, p]) => {
        const list = (Array.isArray(t) ? t : (t.templates ?? [])).filter((x) => x.active !== false);
        setTemplates(list);
        setFields(Array.isArray(p) ? p : (p.placeholders ?? []));
      })
      .catch((e) => setError(e.message));
  }, []);

  const pick = (id) => {
    const t = templates.find((x) => x.id === id);
    if (t) onChange({ templateId: id, subject: t.subject, body: t.body, name: t.name });
  };

  const insert = (key) => {
    const el = area.current;
    const token = `{{${key}}}`;
    const at = el ? el.selectionStart : value.body.length;
    const end = el ? el.selectionEnd : at;
    // Places to sign go on their own line.
    const sign = key.startsWith('sign.') || key.startsWith('initials.');
    const before = value.body.slice(0, at);
    const pre = sign && before && !before.endsWith('\n') ? '\n' : '';
    const post = sign ? '\n' : '';
    const body = before + pre + token + post + value.body.slice(end);
    onChange({ ...value, body });
    requestAnimationFrame(() => {
      if (!el) return;
      const pos = at + pre.length + token.length + post.length;
      el.focus();
      el.setSelectionRange(pos, pos);
    });
  };

  const data = fields.filter((f) => f.group !== 'sign');
  const sign = fields.filter((f) => f.group === 'sign');

  return (
    <Stack gap="sm">
      {error ? <Alert color="red">{error}</Alert> : null}
      <Select
        label="Letter template"
        placeholder="Appointment, offer, NDA…"
        searchable
        data={templates.map((t) => ({ value: t.id, label: t.name }))}
        value={value.templateId}
        onChange={pick}
        nothingFoundMessage="No template with that name"
      />
      {value.templateId ? (
        <>
          <TextInput label="Subject" value={value.subject} maxLength={160} onChange={(e) => onChange({ ...value, subject: e.currentTarget.value })} />
          <div>
            <Group justify="space-between" mb={4} wrap="nowrap">
              <Text size="sm" fw={500}>
                Letter text
              </Text>
              <Group gap={6}>
                <FieldMenu label="Detail" icon={<IconBraces size={14} />} items={data} onPick={insert} />
                <FieldMenu label="Place to sign" icon={<IconSignature size={14} />} items={sign} onPick={insert} />
              </Group>
            </Group>
            <Textarea
              ref={area}
              aria-label="Letter text"
              value={value.body}
              onChange={(e) => onChange({ ...value, body: e.currentTarget.value })}
              autosize
              minRows={12}
              maxRows={20}
              styles={{ input: { fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace', fontSize: 13, lineHeight: 1.55 } }}
            />
            <Text size="xs" c="dimmed" mt={4}>
              Blank line = new paragraph · “- ” starts a bullet · **bold**. Details in {'{{ }}'} are filled in for the employee. Without a place
              to sign, “For the company” and “Accepted by” blocks are added at the end.
            </Text>
          </div>
        </>
      ) : null}
    </Stack>
  );
}

function FieldMenu({ label, icon, items, onPick }) {
  return (
    <Menu position="bottom-end" width={260} shadow="md">
      <Menu.Target>
        <Button size="compact-xs" variant="light" leftSection={icon}>
          {label}
        </Button>
      </Menu.Target>
      <Menu.Dropdown>
        <ScrollArea.Autosize mah={300} type="auto">
          {items.map((f) => (
            <Menu.Item key={f.key} onClick={() => onPick(f.key)}>
              <Text size="sm">{f.label}</Text>
              <Text size="xs" c="dimmed" ff="monospace">
                {`{{${f.key}}}`}
              </Text>
            </Menu.Item>
          ))}
        </ScrollArea.Autosize>
      </Menu.Dropdown>
    </Menu>
  );
}
