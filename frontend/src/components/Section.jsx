import { Badge, Collapse, Group, Paper, Text, UnstyledButton } from '@mantine/core';
import { IconChevronDown } from '@tabler/icons-react';
import { useState } from 'react';

/**
 * A card with a header that folds it away. Click the header (or press Enter/Space on it) to open or close; the
 * chevron turns. Sections always start open (`defaultOpen`); closing one lasts until you leave the page.
 *
 *   <Section id="approvals.stuck" title="Waiting too long" icon={<IconHourglassHigh />} count={10} actions={…}>
 *     …
 *   </Section>
 *
 * `count` stays in the header while closed, so nothing is hidden by surprise. `actions` sit on the right and never
 * toggle the section. Pass `plain` to drop the card border (for sections already inside a card).
 */
export function Section({
  id,
  title,
  icon,
  count,
  countColor = 'gray',
  hint,
  actions,
  defaultOpen = true,
  plain = false,
  children,
  ...rest
}) {
  const [open, setOpen] = useState(defaultOpen);
  const toggle = () => setOpen((o) => !o);
  const body = (
    <>
      <Group justify="space-between" wrap="nowrap" gap="sm" className="hj-section-head">
        <UnstyledButton onClick={toggle} aria-expanded={open} className="hj-section-toggle">
          <Group gap={8} wrap="nowrap" style={{ minWidth: 0 }}>
            <IconChevronDown size={16} stroke={1.8} className="hj-chevron" data-open={open || undefined} />
            {icon ? <span className="hj-section-icon">{icon}</span> : null}
            <Text fw={700} truncate>
              {title}
            </Text>
            {count != null ? (
              <Badge color={countColor} variant="light" style={{ flex: 'none' }}>
                {count}
              </Badge>
            ) : null}
          </Group>
        </UnstyledButton>
        {actions ? (
          <Group gap={6} wrap="nowrap" style={{ flex: 'none' }}>
            {actions}
          </Group>
        ) : null}
      </Group>
      <Collapse expanded={open} transitionDuration={180} transitionTimingFunction="cubic-bezier(0.2, 0.8, 0.2, 1)">
        {hint ? (
          <Text size="sm" c="dimmed" mt="xs">
            {hint}
          </Text>
        ) : null}
        <div style={{ marginTop: 'var(--mantine-spacing-sm)' }}>{children}</div>
      </Collapse>
    </>
  );
  if (plain)
    return (
      <div data-section={id} {...rest}>
        {body}
      </div>
    );
  return (
    <Paper withBorder p="md" data-section={id} {...rest}>
      {body}
    </Paper>
  );
}
