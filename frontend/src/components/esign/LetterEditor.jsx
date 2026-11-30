import { Alert, Select, Stack, TextInput } from '@mantine/core';
import { useEffect, useState } from 'react';
import { documents as docsApi } from '../../api/documents';
import { LetterRichEditor } from './LetterRichEditor';

const BLANK = '__blank__';

/**
 * Step 1 of sending a letter for signing: start from a letter template (appointment, offer, NDA...) or a blank
 * letter (type it, or Import Word), then edit it like a Word document. Changes are for this letter only; templates
 * are edited under Documents → Templates.
 * value: {templateId (null for a blank or Word letter), subject, body (HTML), name}; onChange(next).
 */
export function LetterEditor({ value, onChange }) {
  const [templates, setTemplates] = useState([]);
  const [fields, setFields] = useState([]);
  const [frame, setFrame] = useState(null);
  const [error, setError] = useState(null);
  const [picked, setPicked] = useState(value.templateId ?? (value.body ? BLANK : null));

  useEffect(() => {
    Promise.all([docsApi.templates(), docsApi.placeholders()])
      .then(([t, p]) => {
        setTemplates((t.templates ?? []).filter((x) => x.active !== false));
        setFields(p.placeholders ?? []);
        setFrame(p.frame ?? null);
      })
      .catch((e) => setError(e.message));
  }, []);

  const pick = (id) => {
    setPicked(id);
    if (id === BLANK) {
      onChange({ templateId: null, subject: '', body: frame?.blank ?? '<p></p>', name: '' });
      return;
    }
    const t = templates.find((x) => x.id === id);
    if (t) onChange({ templateId: id, subject: t.subject, body: t.body, name: t.name });
  };

  return (
    <Stack gap="sm">
      {error ? <Alert color="red">{error}</Alert> : null}
      <Select
        label="Start from"
        placeholder="A letter template, or a blank letter"
        searchable
        data={[
          { group: 'Templates', items: templates.map((t) => ({ value: t.id, label: t.name })) },
          { group: 'Other', items: [{ value: BLANK, label: 'Blank letter (type it, or import Word)' }] },
        ]}
        value={picked}
        onChange={(v) => v && pick(v)}
        allowDeselect={false}
        nothingFoundMessage="No template with that name"
      />
      {picked ? (
        <>
          <TextInput
            label="Subject"
            placeholder="e.g. Letter of appointment"
            value={value.subject}
            maxLength={160}
            onChange={(e) => onChange({ ...value, subject: e.currentTarget.value })}
          />
          <LetterRichEditor
            value={value.body}
            onChange={(body) => onChange({ ...value, body })}
            fields={fields}
            frame={frame}
            subject={value.subject}
            onImported={(name, body) => onChange({ ...value, body, subject: value.subject || name })}
          />
        </>
      ) : null}
    </Stack>
  );
}
