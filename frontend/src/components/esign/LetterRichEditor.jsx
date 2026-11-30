import { Button, Checkbox, FileButton, Group, Menu, Modal, ScrollArea, SegmentedControl, SimpleGrid, Stack, Text, TextInput, Tooltip } from '@mantine/core';
import { RichTextEditor } from '@mantine/tiptap';
import '@mantine/tiptap/styles.css';
import { IconBraces, IconFileTypeDocx, IconPlus, IconSignature, IconTable, IconX } from '@tabler/icons-react';
import { mergeAttributes, Node } from '@tiptap/core';
import { Table, TableCell, TableHeader, TableRow } from '@tiptap/extension-table';
import TextAlign from '@tiptap/extension-text-align';
import { useEditor } from '@tiptap/react';
import StarterKit from '@tiptap/starter-kit';
import { useEffect, useMemo, useRef, useState } from 'react';
import { toast } from '../../lib/toast';

/**
 * A letter edited like a Word document: headings, bold, italic, underline, bullet and numbered lists, alignment and
 * tables from the toolbar. Employee and company details ("Employee full name", "Monthly salary") are inserted from a
 * menu and show as labelled chips that fill in for the employee. Signature lines are ordinary text ("Insert
 * signature lines"); the signing fields are placed on them in the next step.
 *
 * value/onChange: the letter as HTML (what the server reads). An older plain-text letter is converted when it opens.
 * "Import Word" loads a .docx into the editor.
 */
export function LetterRichEditor({ value, onChange, fields, minHeight = 320, onImported, frame, subject = '' }) {
  const details = useMemo(() => fields.filter((f) => f.group !== 'sign'), [fields]);
  const labels = useMemo(() => Object.fromEntries(fields.map((f) => [f.key, f.label])), [fields]);
  const last = useRef(null);
  const [importing, setImporting] = useState(false);

  const editor = useEditor(
    {
      extensions: [
        StarterKit.configure({ heading: { levels: [1, 2, 3] }, code: false, codeBlock: false, link: false, strike: false }),
        TextAlign.configure({ types: ['heading', 'paragraph'] }),
        SignTable.configure({ resizable: false }),
        TableRow,
        TableHeader,
        TableCell,
        Field.configure({ labels }),
      ],
      content: asHtml(value, frame, subject),
      immediatelyRender: false,
      onUpdate: ({ editor: ed }) => {
        const html = ed.getHTML();
        last.current = html;
        onChange(html);
      },
    },
    [labels],
  );

  // A new template (or "back to the template text") replaces the content; our own typing does not.
  useEffect(() => {
    if (editor && value !== last.current) {
      last.current = asHtml(value, frame, subject);
      editor.commands.setContent(last.current, { emitUpdate: false });
    }
  }, [value, editor]); // eslint-disable-line react-hooks/exhaustive-deps

  const insertField = (key) => editor?.chain().focus().insertContent([{ type: 'field', attrs: { key } }, { type: 'text', text: ' ' }]).run();
  const [lines, setLines] = useState(false);
  const insertLines = (html) => editor?.chain().focus().insertContent(html).run();

  const importWord = async (file) => {
    if (!file || !editor) return;
    setImporting(true);
    try {
      const mammoth = await import('mammoth/mammoth.browser');
      const { value: html } = await mammoth.convertToHtml({ arrayBuffer: await file.arrayBuffer() });
      editor.commands.setContent(html || '<p></p>');
      const out = editor.getHTML();
      last.current = out;
      if (onImported) onImported(file.name.replace(/\.docx$/i, ''), out);
      else onChange(out);
      toast.ok('Word document loaded. Check the layout; pictures are not brought over.');
    } catch {
      toast.err(new Error('That Word file could not be read. Save it as .docx and try again.'));
    } finally {
      setImporting(false);
    }
  };

  return (
    <RichTextEditor editor={editor} className="hj-letter-editor" style={{ '--hj-letter-min': `${minHeight}px` }}>
      <RichTextEditor.Toolbar>
        <RichTextEditor.ControlsGroup>
          <RichTextEditor.Bold />
          <RichTextEditor.Italic />
          <RichTextEditor.Underline />
        </RichTextEditor.ControlsGroup>
        <RichTextEditor.ControlsGroup>
          <RichTextEditor.H1 />
          <RichTextEditor.H2 />
          <RichTextEditor.H3 />
        </RichTextEditor.ControlsGroup>
        <RichTextEditor.ControlsGroup>
          <RichTextEditor.BulletList />
          <RichTextEditor.OrderedList />
        </RichTextEditor.ControlsGroup>
        <RichTextEditor.ControlsGroup>
          <RichTextEditor.AlignLeft />
          <RichTextEditor.AlignCenter />
          <RichTextEditor.AlignRight />
          <RichTextEditor.AlignJustify />
        </RichTextEditor.ControlsGroup>
        <RichTextEditor.ControlsGroup>
          <RichTextEditor.Hr />
        </RichTextEditor.ControlsGroup>
        <RichTextEditor.ControlsGroup>
          <RichTextEditor.Control
            onClick={() => editor?.chain().focus().insertTable({ rows: 3, cols: 2, withHeaderRow: true }).run()}
            aria-label="Insert table"
            title="Insert table"
          >
            <IconTable size={16} stroke={1.6} />
          </RichTextEditor.Control>
          <RichTextEditor.Undo />
          <RichTextEditor.Redo />
        </RichTextEditor.ControlsGroup>
        <Group gap={6} wrap="wrap">
          <DetailMenu items={details} onPick={insertField} />
          <Tooltip label="Lines for signature, name and date. Place the signing fields on them in the next step." withinPortal>
            <Button size="compact-sm" variant="light" leftSection={<IconSignature size={14} />} onClick={() => setLines(true)}>
              Insert signature lines
            </Button>
          </Tooltip>
          <FileButton onChange={importWord} accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document">
            {(props) => (
              <Button {...props} size="compact-sm" variant="default" loading={importing} leftSection={<IconFileTypeDocx size={14} />}>
                Import Word
              </Button>
            )}
          </FileButton>
        </Group>
      </RichTextEditor.Toolbar>
      <RichTextEditor.Content aria-label="Letter text" />
      <SignLinesDialog
        opened={lines}
        onClose={() => setLines(false)}
        onInsert={(html) => {
          setLines(false);
          insertLines(html);
        }}
      />
    </RichTextEditor>
  );
}

const LINE_CHOICES = [
  { key: 'Signature', long: true, on: true },
  { key: 'Full name', long: true, on: true },
  { key: 'Date', long: false, on: true },
  { key: 'Job title', long: true, on: false },
];
const esc2 = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

/** The signature lines HTML: a block on the left, on the right, or two side by side (a borderless table). */
/** A .docx file as HTML for the letter editor (pictures are not brought over). Throws if it cannot be read. */
export async function wordToHtml(file) {
  const mammoth = await import('mammoth/mammoth.browser');
  const { value: html } = await mammoth.convertToHtml({ arrayBuffer: await file.arrayBuffer() });
  return html || '<p></p>';
}

export function signLinesHtml({ side, headings, lines }) {
  const block = (heading, align) => {
    const a = align ? ` style="text-align: ${align}"` : '';
    const head = heading.trim() ? `<p${a}><strong>${esc2(heading.trim())}</strong></p>` : '';
    return head + lines.map((l) => `<p${a}>${l.long ? '______________________________' : '____________________'}<br>${esc2(l.key)}</p>`).join('');
  };
  if (side === 'both') {
    return `<table data-sign="1"><tbody><tr><td>${block(headings[0])}</td><td>${block(headings[1])}</td></tr></tbody></table><p></p>`;
  }
  return block(headings[side === 'right' ? 1 : 0], side === 'right' ? 'right' : null) + '<p></p>';
}

/** Choose where the signature lines go (left, right or both sides) and which lines (tick, untick, add your own). */
function SignLinesDialog({ opened, onClose, onInsert }) {
  const [side, setSide] = useState('both');
  const [headings, setHeadings] = useState(['Employee', 'For the company']);
  const [choices, setChoices] = useState(LINE_CHOICES);
  const [custom, setCustom] = useState('');
  const picked = choices.filter((c) => c.on);
  const addCustom = () => {
    const k = custom.trim();
    if (!k || choices.some((c) => c.key.toLowerCase() === k.toLowerCase())) return;
    setChoices((cs) => [...cs, { key: k, long: true, on: true, custom: true }]);
    setCustom('');
  };
  return (
    <Modal opened={opened} onClose={onClose} title={<Text fw={700}>Insert signature lines</Text>} centered size="md">
      <Stack gap="md">
        <SegmentedControl
          fullWidth
          value={side}
          onChange={setSide}
          data={[
            { value: 'left', label: 'Left' },
            { value: 'both', label: 'Both sides' },
            { value: 'right', label: 'Right' },
          ]}
        />
        <SimpleGrid cols={side === 'both' ? 2 : 1}>
          {side !== 'right' ? (
            <TextInput label={side === 'both' ? 'Left heading' : 'Heading'} value={headings[0]} onChange={(e) => setHeadings([e.currentTarget.value, headings[1]])} placeholder="e.g. Employee" />
          ) : null}
          {side !== 'left' ? (
            <TextInput label={side === 'both' ? 'Right heading' : 'Heading'} value={headings[1]} onChange={(e) => setHeadings([headings[0], e.currentTarget.value])} placeholder="e.g. For the company" />
          ) : null}
        </SimpleGrid>
        <div>
          <Text size="sm" fw={500} mb={6}>
            Lines
          </Text>
          <Stack gap={6}>
            {choices.map((c, i) => (
              <Group key={c.key} justify="space-between" wrap="nowrap">
                <Checkbox label={c.key} checked={c.on} onChange={(e) => setChoices((cs) => cs.map((x, j) => (j === i ? { ...x, on: e.currentTarget.checked } : x)))} />
                {c.custom ? (
                  <Button size="compact-xs" variant="subtle" color="gray" aria-label={`Remove ${c.key}`} onClick={() => setChoices((cs) => cs.filter((_, j) => j !== i))}>
                    <IconX size={12} />
                  </Button>
                ) : null}
              </Group>
            ))}
          </Stack>
          <Group gap={6} mt="xs" wrap="nowrap" align="flex-end">
            <TextInput
              style={{ flex: 1 }}
              size="xs"
              placeholder="Add a line, e.g. Employee ID, Witness"
              aria-label="Add a line"
              value={custom}
              onChange={(e) => setCustom(e.currentTarget.value)}
              onKeyDown={(e) => e.key === 'Enter' && (e.preventDefault(), addCustom())}
              maxLength={40}
            />
            <Button size="xs" variant="light" leftSection={<IconPlus size={14} />} onClick={addCustom} disabled={!custom.trim()}>
              Add
            </Button>
          </Group>
        </div>
        <Text size="xs" c="dimmed">
          These are lines in the letter. In the next steps you drag the Signature, Name and Date fields onto them.
        </Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!picked.length} onClick={() => onInsert(signLinesHtml({ side, headings, lines: picked }))}>
            Insert
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** Tables, plus a marker for signature lines side by side (printed without borders). */
const SignTable = Table.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      sign: {
        default: null,
        parseHTML: (el) => el.getAttribute('data-sign'),
        renderHTML: (a) => (a.sign ? { 'data-sign': a.sign } : {}),
      },
    };
  },
});

function DetailMenu({ items, onPick }) {
  return (
    <Menu position="bottom-start" width={260} shadow="md">
      <Menu.Target>
        <Button size="compact-sm" variant="light" leftSection={<IconBraces size={14} />}>
          Insert detail
        </Button>
      </Menu.Target>
      <Menu.Dropdown>
        <ScrollArea.Autosize mah={320} type="auto">
          {items.map((f) => (
            <Menu.Item key={f.key} onClick={() => onPick(f.key)}>
              <Text size="sm">{f.label}</Text>
            </Menu.Item>
          ))}
        </ScrollArea.Autosize>
      </Menu.Dropdown>
    </Menu>
  );
}

/** An employee or company detail: one chip showing its plain name; filled in for the employee on the letter. */
const Field = Node.create({
  name: 'field',
  group: 'inline',
  inline: true,
  atom: true,
  selectable: true,
  addOptions() {
    return { labels: {} };
  },
  addAttributes() {
    return { key: { default: null, parseHTML: (el) => el.getAttribute('data-field') } };
  },
  parseHTML() {
    return [{ tag: 'span[data-field]' }];
  },
  renderHTML({ node, HTMLAttributes }) {
    const key = node.attrs.key;
    const sign = /^(sign|initials|date)\./.test(key);
    return ['span', mergeAttributes(HTMLAttributes, { 'data-field': key, class: sign ? 'hj-chip hj-chip-sign' : 'hj-chip' }), this.options.labels[key] ?? key];
  },
});

// ---------------------------------------------------------------- older plain-text letters -> HTML

const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const inline = (line) =>
  esc(line)
    .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
    .replace(/\{\{\s*([a-z_.]+)\s*\}\}/g, '<span data-field="$1"></span>');

/**
 * The letter as HTML: HTML stays as it is. The older text format (blank lines, "- " bullets, **bold**) is converted
 * and, with `frame` ({head, close}: the letterhead and closing), placed inside it so the whole letter is editable.
 */
export function asHtml(text = '', frame = null, subject = '') {
  if (!text) return frame?.blank ?? '<p></p>';
  if (text.trimStart().startsWith('<')) return text;
  const body = legacyHtml(text);
  if (!frame) return body;
  const title = `<h3 style="text-align: center"><u>Subject: ${esc(subject)}</u></h3>`;
  return frame.head + title + body + frame.close;
}

function legacyHtml(text) {
  return text
    .replace(/\r\n?/g, '\n')
    .split(/\n\s*\n/)
    .map((b) => b.trim())
    .filter(Boolean)
    .map((block) => {
      const out = [];
      let para = [];
      let list = [];
      const flush = () => {
        if (para.length) out.push(`<p>${para.map(inline).join('<br>')}</p>`);
        if (list.length) out.push(`<ul>${list.map((l) => `<li><p>${inline(l)}</p></li>`).join('')}</ul>`);
        para = [];
        list = [];
      };
      for (const ln of block.split('\n')) {
        const m = ln.match(/^\s*[-•]\s+(.*)$/);
        if (m) {
          if (para.length) flush();
          list.push(m[1]);
        } else {
          if (list.length) flush();
          para.push(ln);
        }
      }
      flush();
      return out.join('');
    })
    .join('');
}
