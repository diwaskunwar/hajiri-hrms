import {
  ActionIcon,
  Alert,
  Badge,
  Button,
  Checkbox,
  Drawer,
  Group,
  Modal,
  Paper,
  Progress,
  ScrollArea,
  Select,
  Stack,
  Table,
  Tabs,
  Text,
  Textarea,
  TextInput,
} from '@mantine/core';
import { IconBriefcase, IconCopy, IconPlus, IconTrash, IconX } from '@tabler/icons-react';
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { JD_STATUS, jobs } from '../../api/jobs';
import { EmptyState } from '../../components/EmptyState';
import { JdView } from '../../components/jobs/JdView';
import { SectionTitle } from '../../components/PageHeader';
import { fmtDate } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

/** The job description library: a versioned description per designation, acknowledged by the people who hold it. */
export default function JobDescriptionsPage() {
  const q = useQuery(() => jobs.jds(), []);
  const cat = useQuery(() => jobs.catalogue(), []);
  const [open, setOpen] = useState(null); // {id} or {new: true}
  const [creating, setCreating] = useState(false);
  const rows = q.data?.jds ?? [];
  // Newest version per designation first, older ones after.
  const current = rows.filter((r, i) => rows.findIndex((x) => x.designationId === r.designationId) === i);

  return (
    <Stack gap="md">
      <SectionTitle
        hint="Publish a description and everyone holding the designation is asked to read and acknowledge it. A published version is never edited: make a new version."
        actions={
          <Button size="xs" leftSection={<IconPlus size={14} />} onClick={() => setCreating(true)}>
            New job description
          </Button>
        }
      >
        Job descriptions
      </SectionTitle>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      {!q.loading && !rows.length ? (
        <EmptyState title="No job descriptions yet" hint="Write one per designation: purpose, responsibilities, requirements and KPIs." />
      ) : (
        <Paper withBorder radius="md">
          <ScrollArea>
            <Table highlightOnHover verticalSpacing="xs" miw={680}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Designation</Table.Th>
                  <Table.Th>Title</Table.Th>
                  <Table.Th>Version</Table.Th>
                  <Table.Th>Status</Table.Th>
                  <Table.Th w={200}>Acknowledged</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {current.map((r) => {
                  const live = rows.find((x) => x.designationId === r.designationId && x.status === 'published');
                  return (
                    <Table.Tr key={r.id} style={{ cursor: 'pointer' }} onClick={() => setOpen({ id: r.id })}>
                      <Table.Td>{r.designation}</Table.Td>
                      <Table.Td>{r.title}</Table.Td>
                      <Table.Td>
                        v{r.version}
                        {live && live.id !== r.id ? (
                          <Text span size="xs" c="dimmed">
                            {' '}
                            (v{live.version} in force)
                          </Text>
                        ) : null}
                      </Table.Td>
                      <Table.Td>
                        <Badge variant="light" color={JD_STATUS[r.status].color}>
                          {JD_STATUS[r.status].label}
                        </Badge>
                      </Table.Td>
                      <Table.Td>
                        {live && live.requiresAck && live.holders ? (
                          <Stack gap={2}>
                            <Text size="xs">
                              {live.acknowledged} of {live.holders}
                            </Text>
                            <Progress size="sm" value={(100 * live.acknowledged) / live.holders} />
                          </Stack>
                        ) : (
                          <Text size="xs" c="dimmed">
                            —
                          </Text>
                        )}
                      </Table.Td>
                    </Table.Tr>
                  );
                })}
              </Table.Tbody>
            </Table>
          </ScrollArea>
        </Paper>
      )}
      {creating ? (
        <NewModal
          designations={cat.data?.designations ?? []}
          taken={new Set(rows.filter((r) => r.status === 'draft').map((r) => r.designationId))}
          onClose={() => setCreating(false)}
          onCreated={async (jd) => {
            setCreating(false);
            await q.reload();
            setOpen({ id: jd.id });
          }}
        />
      ) : null}
      {open ? (
        <JdDrawer
          id={open.id}
          versions={rows}
          onSwitch={(id) => setOpen({ id })}
          onClose={() => setOpen(null)}
          onChanged={() => q.reload()}
        />
      ) : null}
    </Stack>
  );
}

function NewModal({ designations, taken, onClose, onCreated }) {
  const [designationId, setDesignationId] = useState(null);
  const [busy, setBusy] = useState(false);
  const d = designations.find((x) => x.id === designationId);
  const create = async () => {
    setBusy(true);
    try {
      const r = await jobs.createJd({ designationId, title: d.nameEn, responsibilities: [], requirements: [], kpis: [] });
      onCreated(r.jd);
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title="New job description" centered>
      <Stack>
        <Select
          label="Designation"
          searchable
          data={designations.filter((x) => x.active).map((x) => ({ value: x.id, label: x.nameEn, disabled: taken.has(x.id) }))}
          value={designationId}
          onChange={setDesignationId}
          description="A designation that already has a draft is greyed out: edit that draft."
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={create} loading={busy} disabled={!designationId}>
            Create draft
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function ListEditor({ label, items, onChange, placeholder }) {
  return (
    <Stack gap={6}>
      <Text size="sm" fw={500}>
        {label}
      </Text>
      {items.map((v, i) => (
        <Group key={i} gap={6} wrap="nowrap">
          <TextInput
            style={{ flex: 1 }}
            aria-label={`${label} ${i + 1}`}
            value={v}
            placeholder={placeholder}
            maxLength={500}
            onChange={(e) => onChange(items.map((x, j) => (j === i ? e.currentTarget.value : x)))}
          />
          <ActionIcon variant="subtle" color="red" aria-label="Remove" onClick={() => onChange(items.filter((_, j) => j !== i))}>
            <IconX size={14} />
          </ActionIcon>
        </Group>
      ))}
      <Button size="compact-xs" variant="subtle" leftSection={<IconPlus size={12} />} style={{ alignSelf: 'flex-start' }} onClick={() => onChange([...items, ''])}>
        Add {label.toLowerCase().replace(/s$/, '')}
      </Button>
    </Stack>
  );
}

function JdDrawer({ id, versions, onSwitch, onClose, onChanged }) {
  const q = useQuery(() => jobs.jd(id), [id]);
  const jd = q.data?.jd;
  const nav = useNavigate();
  const [busy, setBusy] = useState(null);
  const other = jd ? versions.filter((v) => v.designationId === jd.designationId) : [];

  const act = async (name, fn, ok) => {
    setBusy(name);
    try {
      const r = await fn();
      if (ok) toast.ok(ok);
      await onChanged();
      if (r?.jd && r.jd.id !== id) onSwitch(r.jd.id);
      else await q.reload();
      return r;
    } catch (e) {
      toast.err(e);
      return null;
    } finally {
      setBusy(null);
    }
  };

  return (
    <Drawer opened onClose={onClose} position="right" size="xl" title={jd ? `${jd.designation}: v${jd.version}` : 'Job description'}>
      {!jd ? null : (
        <Stack>
          <Group justify="space-between">
            <Group gap="xs">
              <Badge variant="light" color={JD_STATUS[jd.status].color}>
                {JD_STATUS[jd.status].label}
              </Badge>
              {jd.publishedAt ? (
                <Text size="xs" c="dimmed">
                  published {fmtDate(jd.publishedAt.slice(0, 10))}
                </Text>
              ) : null}
            </Group>
            {other.length > 1 ? (
              <Select
                size="xs"
                aria-label="Version"
                w={180}
                data={other.map((v) => ({ value: v.id, label: `v${v.version} · ${JD_STATUS[v.status].label}` }))}
                value={id}
                onChange={(v) => v && onSwitch(v)}
                allowDeselect={false}
              />
            ) : null}
          </Group>
          <Tabs defaultValue="content">
            <Tabs.List>
              <Tabs.Tab value="content">Description</Tabs.Tab>
              {jd.status !== 'draft' ? <Tabs.Tab value="acks">Acknowledgements ({jd.acknowledgements.length})</Tabs.Tab> : null}
            </Tabs.List>
            <Tabs.Panel value="content" pt="md">
              {jd.status === 'draft' ? (
                <DraftEditor
                  key={jd.id}
                  jd={jd}
                  busy={busy}
                  onSave={(body) => act('save', () => jobs.updateJd(jd.id, body), 'Draft saved.')}
                  onPublish={async (body) => {
                    const saved = await act('publish', () => jobs.updateJd(jd.id, body));
                    if (saved) await act('publish', () => jobs.jdAction(jd.id, 'publish'), 'Published. Holders are asked to acknowledge it.');
                  }}
                  onDelete={() => act('del', () => jobs.deleteJd(jd.id), 'Draft deleted.').then((r) => r !== null && onClose())}
                />
              ) : (
                <Stack>
                  <JdView jd={jd} />
                  <Group>
                    <Button
                      size="xs"
                      variant="default"
                      leftSection={<IconCopy size={14} />}
                      loading={busy === 'nv'}
                      onClick={() => act('nv', () => jobs.jdAction(jd.id, 'new-version'), 'New draft version made.')}
                    >
                      New version
                    </Button>
                    {jd.status === 'published' ? (
                      <>
                        <Button
                          size="xs"
                          variant="light"
                          leftSection={<IconBriefcase size={14} />}
                          loading={busy === 'job'}
                          onClick={async () => {
                            const r = await act('job', () => jobs.jdAction(jd.id, 'job-posting'), 'Draft job posting made.');
                            if (r?.jobId) nav('/hiring');
                          }}
                        >
                          Make a job posting
                        </Button>
                        <Button
                          size="xs"
                          variant="subtle"
                          color="red"
                          loading={busy === 'retire'}
                          onClick={() => act('retire', () => jobs.jdAction(jd.id, 'retire'), 'Retired.')}
                        >
                          Retire
                        </Button>
                      </>
                    ) : null}
                  </Group>
                </Stack>
              )}
            </Tabs.Panel>
            <Tabs.Panel value="acks" pt="md">
              <Stack gap="xs">
                {(jd.pending ?? []).length ? (
                  <Alert variant="light" color="yellow" title={`${jd.pending.length} still to acknowledge`}>
                    {jd.pending.map((p) => `${p.name} (${p.empCode})`).join(', ')}
                  </Alert>
                ) : null}
                {jd.acknowledgements.map((a) => (
                  <Group key={a.employeeId} justify="space-between">
                    <Text size="sm">
                      {a.name}{' '}
                      <Text span size="xs" c="dimmed">
                        {a.empCode} · signed as “{a.typedName}”
                      </Text>
                    </Text>
                    <Text size="xs" c="dimmed">
                      {fmtDate(a.at.slice(0, 10))}
                    </Text>
                  </Group>
                ))}
                {!jd.acknowledgements.length ? (
                  <Text size="sm" c="dimmed">
                    Nobody has acknowledged this version yet.
                  </Text>
                ) : null}
              </Stack>
            </Tabs.Panel>
          </Tabs>
        </Stack>
      )}
    </Drawer>
  );
}

function DraftEditor({ jd, busy, onSave, onPublish, onDelete }) {
  const [f, setF] = useState({
    title: jd.title,
    summary: jd.summary,
    responsibilities: jd.responsibilities.length ? jd.responsibilities : [''],
    requirements: jd.requirements.length ? jd.requirements : [''],
    kpis: jd.kpis,
    requiresAck: jd.requiresAck,
  });
  const body = () => ({
    title: f.title.trim(),
    summary: f.summary,
    responsibilities: f.responsibilities.filter((x) => x.trim()),
    requirements: f.requirements.filter((x) => x.trim()),
    kpis: f.kpis.filter((k) => k.title.trim()).map((k) => ({ title: k.title.trim(), target: k.target || null })),
    requiresAck: f.requiresAck,
  });
  return (
    <Stack>
      <TextInput label="Title" required value={f.title} onChange={(e) => setF({ ...f, title: e.currentTarget.value })} maxLength={160} />
      <Textarea
        label="Purpose of the role"
        autosize
        minRows={2}
        value={f.summary}
        onChange={(e) => setF({ ...f, summary: e.currentTarget.value })}
        maxLength={4000}
      />
      <ListEditor
        label="Responsibilities"
        items={f.responsibilities}
        placeholder="What the person does"
        onChange={(v) => setF({ ...f, responsibilities: v })}
      />
      <ListEditor
        label="Requirements"
        items={f.requirements}
        placeholder="Education, experience, licences, skills"
        onChange={(v) => setF({ ...f, requirements: v })}
      />
      <Stack gap={6}>
        <Text size="sm" fw={500}>
          KPIs
        </Text>
        {f.kpis.map((k, i) => (
          <Group key={i} gap={6} wrap="nowrap">
            <TextInput
              style={{ flex: 2 }}
              aria-label={`KPI ${i + 1}`}
              placeholder="Measure"
              value={k.title}
              maxLength={200}
              onChange={(e) => setF({ ...f, kpis: f.kpis.map((x, j) => (j === i ? { ...x, title: e.currentTarget.value } : x)) })}
            />
            <TextInput
              style={{ flex: 1 }}
              aria-label={`KPI ${i + 1} target`}
              placeholder="Target"
              value={k.target ?? ''}
              maxLength={120}
              onChange={(e) => setF({ ...f, kpis: f.kpis.map((x, j) => (j === i ? { ...x, target: e.currentTarget.value } : x)) })}
            />
            <ActionIcon variant="subtle" color="red" aria-label="Remove KPI" onClick={() => setF({ ...f, kpis: f.kpis.filter((_, j) => j !== i) })}>
              <IconX size={14} />
            </ActionIcon>
          </Group>
        ))}
        <Button
          size="compact-xs"
          variant="subtle"
          leftSection={<IconPlus size={12} />}
          style={{ alignSelf: 'flex-start' }}
          onClick={() => setF({ ...f, kpis: [...f.kpis, { title: '', target: '' }] })}
        >
          Add KPI
        </Button>
      </Stack>
      <Checkbox
        label="Ask the people who hold this designation to acknowledge it"
        checked={f.requiresAck}
        onChange={(e) => setF({ ...f, requiresAck: e.currentTarget.checked })}
      />
      <Group justify="space-between">
        <Button variant="subtle" color="red" leftSection={<IconTrash size={14} />} loading={busy === 'del'} onClick={onDelete}>
          Delete draft
        </Button>
        <Group>
          <Button variant="default" loading={busy === 'save'} disabled={!f.title.trim()} onClick={() => onSave(body())}>
            Save draft
          </Button>
          <Button
            loading={busy === 'publish'}
            disabled={!f.title.trim() || !f.responsibilities.some((x) => x.trim())}
            onClick={() => onPublish(body())}
          >
            Publish
          </Button>
        </Group>
      </Group>
    </Stack>
  );
}
