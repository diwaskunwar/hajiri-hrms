import { Anchor, Group, Stack, Text, Title } from '@mantine/core';
import { IconChevronLeft } from '@tabler/icons-react';
import { Link } from 'react-router-dom';
import { useEmbedded } from './embedded';

/**
 * The page's header band: title, one line of context and the page's actions on a theme gradient, with the hub's tabs
 * (children) as pills along the bottom.
 */
export function PageHeader({ title, subtitle, actions, back, children }) {
  const embedded = useEmbedded();
  if (embedded) {
    // Inside a hub tab: the hub already shows the title; keep the tab's description and actions on one row.
    if (!subtitle && !actions) return null;
    return (
      <Group justify="space-between" align="center" wrap="wrap" gap="md" mb="lg">
        {subtitle ? (
          <Text c="dimmed" size="sm" maw={680}>
            {subtitle}
          </Text>
        ) : (
          <span />
        )}
        {actions ? (
          <Group gap="xs" wrap="wrap">
            {actions}
          </Group>
        ) : null}
      </Group>
    );
  }
  return (
    <header className="hj-hero">
      {back ? (
        <Anchor
          component={Link}
          to={back.to}
          size="sm"
          underline="never"
          className="hj-hero-back"
          mb={8}
          style={{ display: 'inline-flex', alignItems: 'center', gap: 2, width: 'fit-content' }}
        >
          <IconChevronLeft size={15} stroke={1.8} />
          {back.label}
        </Anchor>
      ) : null}
      <Group justify="space-between" align="center" wrap="wrap" gap="md">
        <Stack gap={4} style={{ minWidth: 0 }}>
          <Title order={1} className="hj-hero-title" fz={{ base: 22, sm: 28 }}>
            {title}
          </Title>
          {subtitle ? (
            <Text className="hj-hero-sub" size="sm" fw={500} maw={720}>
              {subtitle}
            </Text>
          ) : null}
        </Stack>
        {actions ? (
          <Group gap="xs" wrap="wrap">
            {actions}
          </Group>
        ) : null}
      </Group>
      {children ? <div className="hj-hero-tabs">{children}</div> : null}
    </header>
  );
}

/** Section heading inside a page. */
export function SectionTitle({ children, actions, hint }) {
  return (
    <Group justify="space-between" align="flex-end" mb="sm" mt="xs">
      <div>
        <Text fw={600}>{children}</Text>
        {hint ? (
          <Text size="sm" c="dimmed">
            {hint}
          </Text>
        ) : null}
      </div>
      {actions}
    </Group>
  );
}
