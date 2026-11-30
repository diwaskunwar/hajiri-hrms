import { Alert, Badge, Button, Group, Menu, Modal, Paper, ScrollArea, SegmentedControl, Stack, Table, Text, Textarea } from '@mantine/core';
import { IconBolt, IconChevronDown, IconChevronRight, IconDownload, IconX } from '@tabler/icons-react';
import { Fragment, useState } from 'react';
import { finance, money } from '../../api/finance';
import { EmptyState } from '../../components/EmptyState';
import { SectionTitle } from '../../components/PageHeader';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';
import { PageToolbar } from '../../components/PageToolbar';

const STATUS = {
  draft: { label: 'Ready to export', color: 'blue' },
  exported: { label: 'Exported', color: 'green' },
  void: { label: 'Voided', color: 'gray' },
};

/** Vouchers made from locked pay runs, salary payments and contractor bills; exported to Tally or CSV. */
export default function JournalsPage() {
  const [status, setStatus] = useState('');
  const q = useQuery(() => finance.journals(status ? { status } : {}), [status]);
  const [open, setOpen] = useState({});
  const [busy, setBusy] = useState(null);
  const [voiding, setVoiding] = useState(null);
  const [reason, setReason] = useState('');
  const entries = q.data?.entries ?? [];
  const pending = q.data?.pending ?? 0;

  const run = async (name, fn, ok) => {
    setBusy(name);
    try {
      const r = await fn();
      if (ok) toast.ok(typeof ok === 'function' ? ok(r) : ok);
      await q.reload();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(null);
    }
  };

  return (
    <Stack gap="md">
      <SectionTitle
        hint="Journal vouchers for your accounting software. Ledger names must match your Tally ledgers (set them under Chart of accounts)."
        actions={
          <Group gap="xs">
            <Button
              leftSection={<IconBolt size={16} />}
              variant={pending ? 'filled' : 'default'}
              loading={busy === 'gen'}
              onClick={() =>
                run('gen', finance.generate, (r) => (r.created ? `${r.created} voucher(s) created.` : 'Everything is already posted.'))
              }
            >
              Generate vouchers{pending ? ` (${pending})` : ''}
            </Button>
            <Menu position="bottom-end">
              <Menu.Target>
                <Button
                  variant="default"
                  leftSection={<IconDownload size={16} />}
                  rightSection={<IconChevronDown size={14} />}
                  loading={busy === 'exp'}
                >
                  Export ready vouchers
                </Button>
              </Menu.Target>
              <Menu.Dropdown>
                <Menu.Item
                  onClick={() =>
                    run(
                      'exp',
                      () => finance.exportJournals('tally'),
                      'Tally XML downloaded. Import it in Tally: Gateway, Import, Vouchers.',
                    )
                  }
                >
                  Tally XML
                </Menu.Item>
                <Menu.Item onClick={() => run('exp', () => finance.exportJournals('csv'), 'CSV downloaded.')}>CSV (any software)</Menu.Item>
              </Menu.Dropdown>
            </Menu>
          </Group>
        }
      >
        Journals
      </SectionTitle>
      {pending ? (
        <Alert variant="light" color="blue">
          {pending} locked pay run, salary payment or contractor bill item{pending > 1 ? 's have' : ' has'} no voucher yet.
        </Alert>
      ) : null}
      <PageToolbar>
        <SegmentedControl
          size="xs"
          value={status}
          onChange={setStatus}
          data={[
            { value: '', label: 'All' },
            { value: 'draft', label: 'Ready to export' },
            { value: 'exported', label: 'Exported' },
            { value: 'void', label: 'Voided' },
          ]}
        />
      </PageToolbar>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      {!q.loading && !entries.length ? (
        <EmptyState title="No vouchers yet" hint="Lock a pay run, then generate vouchers here." />
      ) : (
        <Paper withBorder radius="md">
          <ScrollArea>
            <Table verticalSpacing="xs" miw={720}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th w={28} />
                  <Table.Th>Voucher</Table.Th>
                  <Table.Th>Date</Table.Th>
                  <Table.Th>Narration</Table.Th>
                  <Table.Th ta="right">Amount</Table.Th>
                  <Table.Th>Status</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {entries.map((e) => (
                  <Fragment key={e.id}>
                    <Table.Tr style={{ cursor: 'pointer' }} onClick={() => setOpen((o) => ({ ...o, [e.id]: !o[e.id] }))}>
                      <Table.Td>{open[e.id] ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}</Table.Td>
                      <Table.Td>
                        <Text size="sm" ff="monospace">
                          {e.number}
                        </Text>
                        <Text size="xs" c="dimmed">
                          {e.sourceLabel}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{e.date}</Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{e.narration}</Text>
                      </Table.Td>
                      <Table.Td ta="right">
                        <Text size="sm">{money(e.total)}</Text>
                      </Table.Td>
                      <Table.Td>
                        <Badge variant="light" color={STATUS[e.status]?.color}>
                          {STATUS[e.status]?.label}
                        </Badge>
                      </Table.Td>
                      <Table.Td onClick={(ev) => ev.stopPropagation()}>
                        {e.status !== 'void' ? (
                          <Group gap={4} wrap="nowrap">
                            <Button
                              size="compact-xs"
                              variant="subtle"
                              onClick={() => run(`x${e.id}`, () => finance.exportJournals('tally', [e.id]), 'Downloaded.')}
                            >
                              Tally
                            </Button>
                            <Button
                              size="compact-xs"
                              variant="subtle"
                              color="red"
                              leftSection={<IconX size={12} />}
                              onClick={() => setVoiding(e)}
                            >
                              Void
                            </Button>
                          </Group>
                        ) : (
                          <Text size="xs" c="dimmed">
                            {e.voidReason}
                          </Text>
                        )}
                      </Table.Td>
                    </Table.Tr>
                    {open[e.id] ? (
                      <Table.Tr>
                        <Table.Td />
                        <Table.Td colSpan={6}>
                          <Table withRowBorders={false} verticalSpacing={2} fz="xs">
                            <Table.Thead>
                              <Table.Tr>
                                <Table.Th>Account</Table.Th>
                                <Table.Th>Cost centre</Table.Th>
                                <Table.Th ta="right">Debit</Table.Th>
                                <Table.Th ta="right">Credit</Table.Th>
                              </Table.Tr>
                            </Table.Thead>
                            <Table.Tbody>
                              {e.lines.map((ln, i) => (
                                <Table.Tr key={i}>
                                  <Table.Td>
                                    {ln.accountCode} {ln.accountName}
                                  </Table.Td>
                                  <Table.Td>{ln.costCentre ?? ''}</Table.Td>
                                  <Table.Td ta="right">{Number(ln.debit) ? money(ln.debit) : ''}</Table.Td>
                                  <Table.Td ta="right">{Number(ln.credit) ? money(ln.credit) : ''}</Table.Td>
                                </Table.Tr>
                              ))}
                            </Table.Tbody>
                          </Table>
                        </Table.Td>
                      </Table.Tr>
                    ) : null}
                  </Fragment>
                ))}
              </Table.Tbody>
            </Table>
          </ScrollArea>
        </Paper>
      )}
      <Modal opened={!!voiding} onClose={() => setVoiding(null)} title={`Void ${voiding?.number ?? ''}?`} centered>
        <Stack>
          <Text size="sm">
            The voucher stays on record as voided; generating again makes a fresh one from the source. Void it in your accounting software
            too if it was already imported.
          </Text>
          <Textarea label="Reason" required value={reason} onChange={(e) => setReason(e.currentTarget.value)} maxLength={300} />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setVoiding(null)}>
              Cancel
            </Button>
            <Button
              color="red"
              disabled={!reason.trim()}
              loading={busy === 'void'}
              onClick={() =>
                run('void', () => finance.voidJournal(voiding.id, reason.trim()), 'Voided.').then(() => {
                  setVoiding(null);
                  setReason('');
                })
              }
            >
              Void
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Stack>
  );
}
