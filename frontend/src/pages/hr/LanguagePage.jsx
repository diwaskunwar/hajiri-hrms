import {
  Badge,
  Button,
  Group,
  Loader,
  Paper,
  SegmentedControl,
  Stack,
  Switch,
  Table,
  Text,
  TextInput,
} from '@mantine/core';
import { IconPlus, IconSearch } from '@tabler/icons-react';
import { useEffect, useMemo, useState } from 'react';
import { settings as settingsApi } from '../../api';
import { builtInNepali, useLanguage } from '../../components/LanguageProvider';
import { PageHeader } from '../../components/PageHeader';
import { toast } from '../../lib/toast';

const SHOWN = 80;

/**
 * Settings > Language & wording: the language and numerals people see by default, whether they may choose their own,
 * and the company's own words for any text on screen (in English, in Nepali, or both). Nothing in the pages changes;
 * the screen translator swaps the words as they are shown.
 */
export default function LanguagePage() {
  const { policy, reloadPolicy } = useLanguage();
  const [draft, setDraft] = useState(null);
  const [dict, setDict] = useState(null);
  const [q, setQ] = useState('');
  const [onlyChanged, setOnlyChanged] = useState(false);
  const [newText, setNewText] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (policy && !draft)
      setDraft({
        defaultLanguage: policy.defaultLanguage ?? 'en',
        numerals: policy.numerals ?? 'latin',
        allowPersonalChoice: policy.allowPersonalChoice !== false,
        wording: { en: { ...(policy.wording?.en ?? {}) }, ne: { ...(policy.wording?.ne ?? {}) } },
      });
  }, [policy, draft]);

  useEffect(() => {
    builtInNepali()
      .then(setDict)
      .catch(() => setDict(new Map()));
  }, []);

  const rows = useMemo(() => {
    if (!dict || !draft) return [];
    const keys = new Set([...dict.keys(), ...Object.keys(draft.wording.en), ...Object.keys(draft.wording.ne)]);
    const needle = q.trim().toLowerCase();
    const out = [];
    for (const k of keys) {
      const en = draft.wording.en[k] ?? '';
      const ne = draft.wording.ne[k] ?? '';
      if (onlyChanged && !en && !ne) continue;
      if (needle && !`${k} ${dict.get(k) ?? ''} ${en} ${ne}`.toLowerCase().includes(needle)) continue;
      out.push(k);
    }
    out.sort((a, b) => a.localeCompare(b));
    return out;
  }, [dict, draft, q, onlyChanged]);

  if (!draft || !dict)
    return (
      <Group justify="center" py="xl">
        <Loader size="sm" />
      </Group>
    );

  const changes = Object.keys(draft.wording.en).length + Object.keys(draft.wording.ne).length;
  const setWord = (lang, k, v) =>
    setDraft((d) => {
      const w = { ...d.wording[lang] };
      if (v.trim()) w[k] = v;
      else delete w[k];
      return { ...d, wording: { ...d.wording, [lang]: w } };
    });

  const save = async () => {
    setSaving(true);
    try {
      await settingsApi.put('language.policy', draft);
      await reloadPolicy();
      toast.ok('Everyone sees the new language settings and wording on their next page.', 'Saved');
    } catch (e) {
      toast.err(e);
    } finally {
      setSaving(false);
    }
  };

  const addText = () => {
    const k = newText.replace(/\s+/g, ' ').trim();
    if (!k) return;
    setDraft((d) => ({ ...d, wording: { ...d.wording, en: { ...d.wording.en, [k]: d.wording.en[k] ?? k } } }));
    setQ(k);
    setNewText('');
  };

  return (
    <Stack gap="md">
      <PageHeader
        title="Language & wording"
        subtitle="Choose the language people see, and change any word on any screen to the words your company uses."
        actions={
          <Button onClick={() => void save()} loading={saving}>
            Save
          </Button>
        }
      />

      <Paper withBorder p="lg">
        <Stack gap="md">
          <Group justify="space-between" wrap="wrap">
            <div>
              <Text fw={500} size="sm">
                Language for everyone
              </Text>
              <Text size="sm" c="dimmed">
                What people see until they choose their own.
              </Text>
            </div>
            <SegmentedControl
              translate="no"
              className="hj-no-translate"
              value={draft.defaultLanguage}
              onChange={(v) => setDraft((d) => ({ ...d, defaultLanguage: v }))}
              data={[
                { value: 'en', label: 'English' },
                { value: 'ne', label: 'नेपाली' },
              ]}
            />
          </Group>
          <Group justify="space-between" wrap="wrap">
            <div>
              <Text fw={500} size="sm">
                Numbers
              </Text>
              <Text size="sm" c="dimmed">
                Show numbers as 123 or as १२३.
              </Text>
            </div>
            <SegmentedControl
              translate="no"
              className="hj-no-translate"
              value={draft.numerals}
              onChange={(v) => setDraft((d) => ({ ...d, numerals: v }))}
              data={[
                { value: 'latin', label: '123' },
                { value: 'devanagari', label: '१२३' },
              ]}
            />
          </Group>
          <Switch
            checked={draft.allowPersonalChoice}
            onChange={(e) => {
              const v = e.currentTarget.checked;
              setDraft((d) => ({ ...d, allowPersonalChoice: v }));
            }}
            label="Let each person choose their own language"
            description="They switch between English and नेपाली from their account menu or the sign-in page."
          />
        </Stack>
      </Paper>

      <Paper withBorder p="lg">
        <Stack gap="sm">
          <Group justify="space-between" wrap="wrap">
            <div>
              <Text fw={500} size="sm">
                Your company&apos;s words {changes ? <Badge size="sm" variant="light">{changes} changed</Badge> : null}
              </Text>
              <Text size="sm" c="dimmed">
                Find a word as it appears on screen, then type what to show instead. Leave a box empty to keep the
                usual word.
              </Text>
            </div>
            <Switch size="sm" checked={onlyChanged} onChange={(e) => setOnlyChanged(e.currentTarget.checked)} label="Only changed" />
          </Group>
          <Group gap="sm" wrap="wrap">
            <TextInput
              style={{ flex: 1, minWidth: 220 }}
              leftSection={<IconSearch size={15} />}
              placeholder="Search for a word, e.g. Leave"
              value={q}
              onChange={(e) => setQ(e.currentTarget.value)}
            />
            <TextInput
              style={{ flex: 1, minWidth: 220 }}
              placeholder="Text on screen that is not in the list"
              value={newText}
              onChange={(e) => setNewText(e.currentTarget.value)}
              onKeyDown={(e) => e.key === 'Enter' && addText()}
              rightSection={
                <Button size="compact-xs" variant="subtle" onClick={addText} aria-label="Add text">
                  <IconPlus size={14} />
                </Button>
              }
            />
          </Group>
          <Table.ScrollContainer minWidth={720}>
            <Table verticalSpacing={6} translate="no" className="hj-no-translate">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Text on screen</Table.Th>
                  <Table.Th>Usual Nepali</Table.Th>
                  <Table.Th>Show in English as</Table.Th>
                  <Table.Th>Show in Nepali as</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {rows.slice(0, SHOWN).map((k) => (
                  <Table.Tr key={k}>
                    <Table.Td>
                      <Text size="sm">{k}</Text>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm" c="dimmed">
                        {dict.get(k) ?? '—'}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <TextInput
                        size="xs"
                        value={draft.wording.en[k] ?? ''}
                        placeholder={k}
                        onChange={(e) => setWord('en', k, e.currentTarget.value)}
                        aria-label={`English wording for ${k}`}
                      />
                    </Table.Td>
                    <Table.Td>
                      <TextInput
                        size="xs"
                        value={draft.wording.ne[k] ?? ''}
                        placeholder={dict.get(k) ?? ''}
                        onChange={(e) => setWord('ne', k, e.currentTarget.value)}
                        aria-label={`Nepali wording for ${k}`}
                      />
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
          <Text size="xs" c="dimmed">
            {rows.length > SHOWN
              ? `Showing ${SHOWN} of ${rows.length}. Search to find the one you want.`
              : `${rows.length} shown.`}{' '}
            A change applies wherever that exact text appears.
          </Text>
        </Stack>
      </Paper>
    </Stack>
  );
}
