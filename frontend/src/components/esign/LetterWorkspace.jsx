import { Group, Modal, ScrollArea, Text } from '@mantine/core';
import { FitWindow } from './fields';

/**
 * A full-screen letter screen: what HR edits on the left, the letter as it will look on the right, buttons at the
 * bottom. Fits the window; only the two sides scroll. Used by "Issue a letter" and the letter template editor.
 */
export function LetterWorkspace({ opened, onClose, title, left, right, footer, busy }) {
  return (
    <Modal
      opened={opened}
      onClose={busy ? () => undefined : onClose}
      fullScreen
      scrollAreaComponent={FitWindow}
      classNames={{ body: 'hj-sw-body', content: 'hj-sw-content' }}
      title={<Text fw={700}>{title}</Text>}
    >
      <div className="hj-letter-split">
        <ScrollArea className="hj-letter-pane" type="auto">
          <div style={{ padding: 14 }}>{left}</div>
        </ScrollArea>
        <ScrollArea className="hj-letter-preview" type="auto">
          <div style={{ padding: 14 }}>{right}</div>
        </ScrollArea>
      </div>
      <Group justify="flex-end" className="hj-sw-foot" gap="xs">
        {footer}
      </Group>
    </Modal>
  );
}
