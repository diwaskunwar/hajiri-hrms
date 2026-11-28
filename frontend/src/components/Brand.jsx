import { Group, Text } from '@mantine/core';

import { APP_NAME, LOGO_SRC, ORG_NAME } from '../brand.js';

/** The Hajiri mark with the organisation name, and the product name as a chip. */
export function Brand({ height = 22, product = true }) {
  return (
    <Group gap={8} wrap="nowrap" align="center" aria-label={`${ORG_NAME} ${APP_NAME}`}>
      <Group gap={6} wrap="nowrap" align="center">
        <img src={LOGO_SRC} alt="" aria-hidden width={height} height={height} style={{ display: 'block', borderRadius: height * 0.22 }} />
        <Text component="span" fz={height * 0.72} fw={700} lh={1} style={{ letterSpacing: '-0.02em', whiteSpace: 'nowrap' }}>
          {ORG_NAME}
        </Text>
      </Group>
      {product ? (
        <Text
          component="span"
          className="mono hj-brand-chip"
          fz={Math.max(10, height * 0.46)}
          fw={600}
          style={{ letterSpacing: '0.06em', borderRadius: 6, padding: '1px 6px', lineHeight: 1.5 }}
        >
          {APP_NAME.toLowerCase()}
        </Text>
      ) : null}
    </Group>
  );
}
