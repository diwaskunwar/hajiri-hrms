import { Alert, Center, Loader, Text } from '@mantine/core';
import { useEffect, useState } from 'react';
import { PdfPages } from './PdfPages';

/**
 * The letter as it will be sent (letterhead, reference, the employee's details filled in), redrawn a moment after
 * the text stops changing. Without an employee each detail shows its name in brackets.
 */
export function LetterPreview({ subject, body, employeeId }) {
  const [pdf, setPdf] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!body) return undefined;
    let alive = true;
    const t = setTimeout(async () => {
      setBusy(true);
      try {
        const res = await fetch('/api/v1/esign/letter-preview', {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ subject, body, employeeId: employeeId ?? null }),
        });
        if (!res.ok) throw new Error(`The preview could not be made (${res.status}).`);
        const bytes = new Uint8Array(await res.arrayBuffer());
        if (alive) {
          setPdf(bytes);
          setError(null);
        }
      } catch (e) {
        if (alive) setError(e.message);
      } finally {
        if (alive) setBusy(false);
      }
    }, 600);
    return () => {
      alive = false;
      clearTimeout(t);
    };
  }, [subject, body, employeeId]);

  if (error) return <Alert color="red">{error}</Alert>;
  if (!pdf)
    return (
      <Center py="xl">
        <Loader size="sm" />
      </Center>
    );
  return (
    <div style={{ position: 'relative', opacity: busy ? 0.7 : 1, transition: 'opacity 150ms' }}>
      <Text size="xs" c="dimmed" ta="center" mb={6}>
        Preview{employeeId ? '' : ': details show their names until you choose the employee'}
      </Text>
      <PdfPages data={pdf} maxWidth={760} />
    </div>
  );
}
