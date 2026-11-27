import { Alert, Badge, Button, Group, Modal, Paper, ScrollArea, Select, Stack, Switch, Table, Tabs, Text, TextInput } from '@mantine/core';
import { IconPlus } from '@tabler/icons-react';
import { useEffect, useState } from 'react';
import { finance } from '../../api/finance';
import { SectionTitle } from '../../components/PageHeader';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

const TYPES = ['asset', 'liability', 'expense', 'income', 'equity'];
const GROUP = { earning: 'Earnings', deduction: 'Deductions', employer_contribution: 'Employer contributions', fixed: 'Other postings' };
const ROLE = { expense: 'Expense (debit)', liability: 'Liability (credit)', asset: 'Asset' };

/** The chart of accounts (named as in the accounting software) and which account each salary component posts to. */
export default function AccountsPage() {
  const acc = useQuery(() => finance.accounts(), []);
  const map = useQuery(() => finance.mapping(), []);
  const [editing, setEditing] = useState(null);
  const [draft, setDraft] = useState({});
  const [saving, setSaving] = useState(false);
  const accounts = acc.data?.accounts ?? [];
  const rows = map.data?.rows ?? [];

  useEffect(() => setDraft({}), [map.data]);

  const options = accounts.filter((a) => a.active).map((a) => ({ value: a.id, label: `${a.code} ${a.name}` }));
  const key = (r) => `${r.key}|${r.role}`;
  const changed = Object.keys(draft).length;

  const saveMap = async () => {
    setSaving(true);
    try {
      await finance.saveMapping(
        Object.entries(draft).map(([k, accountId]) => {
          const [mk, role] = k.split('|');
          return { key: mk, role, accountId: accountId || null };
        }),
      );
      toast.ok('Posting map saved.');
      await map.reload();
    } catch (e) {
      toast.err(e);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Stack gap="md">
      <SectionTitle hint="Names must match your Tally ledgers exactly: Tally matches vouchers to ledgers by name.">
        Chart of accounts
      </SectionTitle>
      <Tabs defaultValue="map" keepMounted={false}>
        <Tabs.List>
          <Tabs.Tab value="map">Posting map</Tabs.Tab>
          <Tabs.Tab value="accounts">Accounts</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="map" pt="md">
          <Stack gap="sm">
            <Text size="sm" c="dimmed">
              Each salary component posts to one account (employer contributions to two: the expense and what is owed). Components without
              their own row use the “Any …” row of their kind.
            </Text>
            {Object.entries(GROUP).map(([g, title]) => {
              const list = rows.filter((r) => r.group === g);
              if (!list.length) return null;
              return (
                <Paper key={g} withBorder radius="md" p="sm">
                  <Text fw={600} size="sm" mb="xs">
                    {title}
                  </Text>
                  <Table verticalSpacing={4}>
                    <Table.Tbody>
                      {list.map((r) => (
                        <Table.Tr key={key(r)}>
                          <Table.Td w="40%">
                            <Text size="sm">{r.label}</Text>
                            <Text size="xs" c="dimmed" ff="monospace">
                              {r.key}
                            </Text>
                          </Table.Td>
                          <Table.Td w="20%">
                            <Text size="xs" c="dimmed">
                              {ROLE[r.role]}
                            </Text>
                          </Table.Td>
                          <Table.Td>
                            <Select
                              size="xs"
                              searchable
                              clearable
                              data={options}
                              value={draft[key(r)] !== undefined ? draft[key(r)] : r.accountId}
                              onChange={(v) => setDraft((d) => ({ ...d, [key(r)]: v }))}
                              placeholder="Not mapped"
                              error={!(draft[key(r)] !== undefined ? draft[key(r)] : r.accountId) && !r.key.startsWith('*') ? ' ' : null}
                            />
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Paper>
              );
            })}
            <Group justify="flex-end" style={{ position: 'sticky', bottom: 0 }}>
              <Button onClick={saveMap} loading={saving} disabled={!changed}>
                Save {changed ? `${changed} change${changed > 1 ? 's' : ''}` : ''}
              </Button>
            </Group>
          </Stack>
        </Tabs.Panel>
        <Tabs.Panel value="accounts" pt="md">
          <Stack gap="sm">
            <Group justify="flex-end">
              <Button
                size="xs"
                leftSection={<IconPlus size={14} />}
                onClick={() => setEditing({ code: '', name: '', type: 'expense', active: true })}
              >
                Add account
              </Button>
            </Group>
            {acc.error ? <Alert color="red">{acc.error}</Alert> : null}
            <Paper withBorder radius="md">
              <ScrollArea>
                <Table highlightOnHover verticalSpacing="xs">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Code</Table.Th>
                      <Table.Th>Name (as in your ledger)</Table.Th>
                      <Table.Th>Type</Table.Th>
                      <Table.Th />
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {accounts.map((a) => (
                      <Table.Tr key={a.id} style={{ cursor: 'pointer', opacity: a.active ? 1 : 0.5 }} onClick={() => setEditing(a)}>
                        <Table.Td ff="monospace">{a.code}</Table.Td>
                        <Table.Td>{a.name}</Table.Td>
                        <Table.Td>
                          <Badge variant="light" size="sm">
                            {a.type}
                          </Badge>
                        </Table.Td>
                        <Table.Td>{a.active ? null : <Text size="xs">inactive</Text>}</Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </ScrollArea>
            </Paper>
          </Stack>
        </Tabs.Panel>
      </Tabs>
      {editing ? (
        <AccountModal
          account={editing}
          onClose={() => setEditing(null)}
          onSaved={async () => {
            setEditing(null);
            await Promise.all([acc.reload(), map.reload()]);
          }}
        />
      ) : null}
    </Stack>
  );
}

function AccountModal({ account, onClose, onSaved }) {
  const [f, setF] = useState({ code: account.code, name: account.name, type: account.type, active: account.active });
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      if (account.id) await finance.updateAccount(account.id, f);
      else await finance.createAccount(f);
      toast.ok('Account saved.');
      onSaved();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title={account.id ? 'Edit account' : 'Add account'} centered>
      <Stack>
        <TextInput label="Code" required value={f.code} onChange={(e) => setF({ ...f, code: e.currentTarget.value })} maxLength={40} />
        <TextInput
          label="Name"
          description="Exactly as the ledger is named in your accounting software"
          required
          value={f.name}
          onChange={(e) => setF({ ...f, name: e.currentTarget.value })}
          maxLength={120}
        />
        <Select label="Type" data={TYPES} value={f.type} onChange={(v) => setF({ ...f, type: v })} allowDeselect={false} />
        <Switch label="Active" checked={f.active} onChange={(e) => setF({ ...f, active: e.currentTarget.checked })} />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={save} loading={busy} disabled={!f.code.trim() || !f.name.trim()}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
