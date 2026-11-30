import '@fontsource/allura/400.css';
import '@fontsource/caveat/400.css';
import '@fontsource/dancing-script/400.css';
import '@fontsource/great-vibes/400.css';
import {
  Alert,
  Button,
  ColorSwatch,
  FileButton,
  Group,
  SegmentedControl,
  SimpleGrid,
  Slider,
  Stack,
  Text,
  TextInput,
  UnstyledButton,
} from '@mantine/core';
import { IconArrowBackUp, IconEraser, IconUpload } from '@tabler/icons-react';
import { useCallback, useEffect, useRef, useState } from 'react';

const W = 900;
const H = 300;
const INKS = { black: '#111827', blue: '#1e3a8a' };
/** Typed styles: handwriting fonts (bundled) and plain ones (the computer's own, with fallbacks). */
export const SIGNATURE_FONTS = [
  { family: 'Great Vibes', label: 'Great Vibes', stack: '"Great Vibes", cursive', group: 'Handwriting' },
  { family: 'Dancing Script', label: 'Dancing Script', stack: '"Dancing Script", cursive', group: 'Handwriting' },
  { family: 'Allura', label: 'Allura', stack: 'Allura, cursive', group: 'Handwriting' },
  { family: 'Caveat', label: 'Caveat', stack: 'Caveat, cursive', group: 'Handwriting' },
  { family: 'Times New Roman', label: 'Times New Roman', stack: '"Times New Roman", Times, "Liberation Serif", serif', group: 'Plain' },
  { family: 'Georgia', label: 'Georgia', stack: 'Georgia, "DejaVu Serif", serif', group: 'Plain' },
  { family: 'Arial', label: 'Arial', stack: 'Arial, Helvetica, "Liberation Sans", sans-serif', group: 'Plain' },
  { family: 'Courier New', label: 'Courier New', stack: '"Courier New", Courier, "Liberation Mono", monospace', group: 'Plain' },
];
const stackOf = (family) => SIGNATURE_FONTS.find((f) => f.family === family)?.stack ?? `"${family}", cursive`;
const UPLOAD_MAX = 5 * 1024 * 1024;

/** The non-transparent part of a canvas, as a new PNG data URL with a small margin; null when it is empty. */
export function trimmedPng(canvas, margin = 12) {
  const ctx = canvas.getContext('2d');
  const { width, height } = canvas;
  const px = ctx.getImageData(0, 0, width, height).data;
  let x0 = width,
    y0 = height,
    x1 = -1,
    y1 = -1;
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      if (px[(y * width + x) * 4 + 3] > 8) {
        if (x < x0) x0 = x;
        if (x > x1) x1 = x;
        if (y < y0) y0 = y;
        if (y > y1) y1 = y;
      }
    }
  }
  if (x1 < 0) return null;
  x0 = Math.max(0, x0 - margin);
  y0 = Math.max(0, y0 - margin);
  x1 = Math.min(width - 1, x1 + margin);
  y1 = Math.min(height - 1, y1 + margin);
  const out = document.createElement('canvas');
  out.width = x1 - x0 + 1;
  out.height = y1 - y0 + 1;
  out.getContext('2d').drawImage(canvas, x0, y0, out.width, out.height, 0, 0, out.width, out.height);
  return out.toDataURL('image/png');
}

/**
 * Draw (smooth strokes, undo), type (handwriting fonts) or upload (a photo or scan; the paper is made transparent)
 * a signature. Calls onChange with a trimmed transparent PNG data URL, or null while there is nothing.
 */
export function SignaturePad({ defaultName = '', onChange, initial = 'draw', nameLabel = 'Your full name' }) {
  const [mode, setMode] = useState(initial);
  return (
    <Stack gap="sm">
      <SegmentedControl
        fullWidth
        value={mode}
        onChange={(m) => {
          setMode(m);
          onChange(null);
        }}
        data={[
          { value: 'draw', label: 'Draw' },
          { value: 'type', label: 'Type' },
          { value: 'upload', label: 'Upload' },
        ]}
      />
      {mode === 'draw' ? <DrawPad onChange={onChange} /> : null}
      {mode === 'type' ? <TypePad defaultName={defaultName} onChange={onChange} nameLabel={nameLabel} /> : null}
      {mode === 'upload' ? <UploadPad onChange={onChange} /> : null}
    </Stack>
  );
}

/** Initials from a name: the first letter of each word, at most three ("Sita Kumari Sharma" → "SKS"). */
export function initialsOf(name = '') {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 3)
    .map((w) => w[0].toUpperCase())
    .join('');
}

/** Text drawn in a handwriting font as a trimmed transparent PNG data URL (used for initials typed for you). */
export async function typedPng(text, family = SIGNATURE_FONTS[0].family, ink = 'blue') {
  await document.fonts.load(`64px "${family}"`, text).catch(() => undefined);
  const canvas = document.createElement('canvas');
  canvas.width = 480;
  canvas.height = 200;
  const c = canvas.getContext('2d');
  c.font = `110px ${stackOf(family)}`;
  c.fillStyle = INKS[ink];
  c.fillText(text, 30, 140);
  return trimmedPng(canvas);
}

function Surface({ canvasRef, children, ...handlers }) {
  return (
    <div style={{ position: 'relative' }}>
      <canvas
        ref={canvasRef}
        width={W}
        height={H}
        {...handlers}
        style={{
          width: '100%',
          aspectRatio: `${W} / ${H}`,
          border: '1px solid var(--mantine-color-gray-4)',
          borderRadius: 8,
          background: '#fff',
          touchAction: 'none',
          display: 'block',
          cursor: handlers.onPointerDown ? 'crosshair' : 'default',
        }}
      />
      <div
        style={{
          position: 'absolute',
          left: '6%',
          right: '6%',
          bottom: '24%',
          borderBottom: '1px dashed #9aa2ad',
          pointerEvents: 'none',
        }}
      />
      <span style={{ position: 'absolute', left: '6%', bottom: '25%', fontSize: 18, color: '#9aa2ad', pointerEvents: 'none' }}>×</span>
      {children}
    </div>
  );
}

function DrawPad({ onChange }) {
  const canvasRef = useRef(null);
  const strokes = useRef([]); // [{ink, width, points: [[x, y]]}]
  const current = useRef(null);
  const [ink, setInk] = useState('blue');
  const [width, setWidth] = useState(4);
  const [count, setCount] = useState(0);

  const redraw = useCallback(() => {
    const c = canvasRef.current.getContext('2d');
    c.clearRect(0, 0, W, H);
    for (const s of strokes.current) {
      c.strokeStyle = INKS[s.ink];
      c.lineWidth = s.width;
      c.lineCap = 'round';
      c.lineJoin = 'round';
      const p = s.points;
      c.beginPath();
      c.moveTo(p[0][0], p[0][1]);
      if (p.length === 1) c.lineTo(p[0][0] + 0.1, p[0][1]);
      // Quadratic curves through the midpoints: smooth lines from jittery pointer samples.
      for (let i = 1; i < p.length - 1; i++) {
        const mx = (p[i][0] + p[i + 1][0]) / 2;
        const my = (p[i][1] + p[i + 1][1]) / 2;
        c.quadraticCurveTo(p[i][0], p[i][1], mx, my);
      }
      if (p.length > 1) c.lineTo(p[p.length - 1][0], p[p.length - 1][1]);
      c.stroke();
    }
  }, []);

  const emit = () => {
    setCount(strokes.current.length);
    onChange(strokes.current.length ? trimmedPng(canvasRef.current) : null);
  };

  const point = (e) => {
    const r = canvasRef.current.getBoundingClientRect();
    return [((e.clientX - r.left) / r.width) * W, ((e.clientY - r.top) / r.height) * H];
  };

  return (
    <Stack gap="xs">
      <Surface
        canvasRef={canvasRef}
        onPointerDown={(e) => {
          e.preventDefault();
          canvasRef.current.setPointerCapture(e.pointerId);
          current.current = { ink, width, points: [point(e)] };
          strokes.current.push(current.current);
          redraw();
        }}
        onPointerMove={(e) => {
          if (!current.current) return;
          const evs = e.nativeEvent.getCoalescedEvents?.() ?? [e.nativeEvent];
          for (const ev of evs) current.current.points.push(point(ev));
          redraw();
        }}
        onPointerUp={() => {
          if (!current.current) return;
          current.current = null;
          emit();
        }}
        onPointerCancel={() => {
          current.current = null;
          emit();
        }}
      >
        {count === 0 ? (
          <Text
            c="dimmed"
            size="sm"
            style={{
              position: 'absolute',
              inset: 0,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              pointerEvents: 'none',
            }}
          >
            Sign here with your finger, a pen or the mouse
          </Text>
        ) : null}
      </Surface>
      <Group justify="space-between" wrap="wrap" gap="xs">
        <Group gap="xs">
          {Object.entries(INKS).map(([k, v]) => (
            <UnstyledButton key={k} onClick={() => setInk(k)} aria-label={`${k} ink`}>
              <ColorSwatch
                color={v}
                size={22}
                style={{ outline: ink === k ? '2px solid var(--mantine-color-blue-5)' : 'none', outlineOffset: 2 }}
              />
            </UnstyledButton>
          ))}
          <Slider w={110} min={2} max={8} step={1} value={width} onChange={setWidth} label={(v) => `Pen ${v}`} size="sm" />
        </Group>
        <Group gap={4}>
          <Button
            size="compact-sm"
            variant="subtle"
            color="gray"
            leftSection={<IconArrowBackUp size={14} />}
            disabled={!count}
            onClick={() => {
              strokes.current.pop();
              redraw();
              emit();
            }}
          >
            Undo
          </Button>
          <Button
            size="compact-sm"
            variant="subtle"
            color="gray"
            leftSection={<IconEraser size={14} />}
            disabled={!count}
            onClick={() => {
              strokes.current = [];
              redraw();
              emit();
            }}
          >
            Clear
          </Button>
        </Group>
      </Group>
    </Stack>
  );
}

function TypePad({ defaultName, onChange, nameLabel }) {
  const [name, setName] = useState(defaultName);
  const [font, setFont] = useState(SIGNATURE_FONTS[0].family);
  const [ink, setInk] = useState('blue');
  const canvasRef = useRef(null);
  const [previews, setPreviews] = useState({});

  // Draw the chosen style on the canvas once its font has loaded (canvas text does not wait for web fonts).
  useEffect(() => {
    let cancelled = false;
    (async () => {
      await Promise.all(SIGNATURE_FONTS.map((f) => document.fonts.load(`64px "${f.family}"`, name || 'Aa').catch(() => undefined)));
      if (cancelled) return;
      const text = name.trim();
      const draw = (canvas, family) => {
        const c = canvas.getContext('2d');
        c.clearRect(0, 0, canvas.width, canvas.height);
        if (!text) return;
        let size = Math.round(canvas.height * 0.48);
        do {
          c.font = `${size}px ${stackOf(family)}`;
          size -= 4;
        } while (c.measureText(text).width > canvas.width * 0.88 && size > 18);
        c.fillStyle = INKS[ink];
        c.textBaseline = 'alphabetic';
        c.fillText(text, canvas.width * 0.06, canvas.height * 0.72);
      };
      draw(canvasRef.current, font);
      onChange(text ? trimmedPng(canvasRef.current) : null);
      const p = {};
      for (const f of SIGNATURE_FONTS) {
        const cv = document.createElement('canvas');
        cv.width = 360;
        cv.height = 110;
        draw(cv, f.family);
        p[f.family] = text ? cv.toDataURL('image/png') : null;
      }
      setPreviews(p);
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [name, font, ink]);

  return (
    <Stack gap="xs">
      <TextInput label={nameLabel} value={name} onChange={(e) => setName(e.currentTarget.value)} maxLength={60} autoFocus />
      {['Handwriting', 'Plain'].map((g) => (
        <div key={g}>
          <Text size="xs" fw={600} c="dimmed" mb={4}>
            {g}
          </Text>
          <SimpleGrid cols={{ base: 2, sm: 4 }} spacing="xs">
            {SIGNATURE_FONTS.filter((f) => f.group === g).map((f) => (
              <UnstyledButton
                key={f.family}
                onClick={() => setFont(f.family)}
                aria-label={`Style ${f.label}`}
                style={{
                  border: `2px solid ${font === f.family ? 'var(--mantine-color-blue-5)' : 'var(--mantine-color-gray-3)'}`,
                  borderRadius: 8,
                  background: '#fff',
                  height: 56,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  overflow: 'hidden',
                }}
              >
                {previews[f.family] ? (
                  <img src={previews[f.family]} alt="" style={{ maxWidth: '95%', maxHeight: 48 }} />
                ) : (
                  <Text c="dimmed" size="xs">
                    {f.label}
                  </Text>
                )}
              </UnstyledButton>
            ))}
          </SimpleGrid>
        </div>
      ))}
      <Group gap="xs">
        {Object.entries(INKS).map(([k, v]) => (
          <UnstyledButton key={k} onClick={() => setInk(k)} aria-label={`${k} ink`}>
            <ColorSwatch
              color={v}
              size={20}
              style={{ outline: ink === k ? '2px solid var(--mantine-color-blue-5)' : 'none', outlineOffset: 2 }}
            />
          </UnstyledButton>
        ))}
      </Group>
      <Surface canvasRef={canvasRef} />
    </Stack>
  );
}

function UploadPad({ onChange }) {
  const canvasRef = useRef(null);
  const [img, setImg] = useState(null);
  const [threshold, setThreshold] = useState(185);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!img) return;
    const canvas = canvasRef.current;
    const c = canvas.getContext('2d');
    c.clearRect(0, 0, W, H);
    // Fit the photo in the pad.
    const scale = Math.min((W * 0.94) / img.width, (H * 0.9) / img.height);
    const w = img.width * scale;
    const h = img.height * scale;
    c.drawImage(img, (W - w) / 2, (H - h) / 2, w, h);
    // Paper to transparent: pixels lighter than the threshold vanish, the rest keep their colour with soft edges.
    const data = c.getImageData(0, 0, W, H);
    const px = data.data;
    for (let i = 0; i < px.length; i += 4) {
      const lum = 0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2];
      if (lum >= threshold) px[i + 3] = 0;
      else {
        const edge = Math.min(1, (threshold - lum) / 40);
        px[i + 3] = Math.round(px[i + 3] * edge);
      }
    }
    c.putImageData(data, 0, 0);
    onChange(trimmedPng(canvas));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [img, threshold]);

  const load = (file) => {
    setError(null);
    if (!file) return;
    if (!/^image\/(png|jpeg|webp)$/.test(file.type)) return setError('Choose a PNG, JPG or WebP image.');
    if (file.size > UPLOAD_MAX) return setError('The image is too large (max 5 MB).');
    const url = URL.createObjectURL(file);
    const im = new Image();
    im.onload = () => {
      setImg(im);
      URL.revokeObjectURL(url);
    };
    im.onerror = () => setError('The image could not be read.');
    im.src = url;
  };

  return (
    <Stack gap="xs">
      <FileButton onChange={load} accept="image/png,image/jpeg,image/webp">
        {(props) => (
          <Button {...props} variant="default" leftSection={<IconUpload size={16} />}>
            {img ? 'Choose another image' : 'Choose an image of your signature'}
          </Button>
        )}
      </FileButton>
      {error ? <Alert color="red">{error}</Alert> : null}
      <Text size="xs" c="dimmed">
        Sign on plain white paper and take a clear photo, or use a scan. The background is removed automatically.
      </Text>
      <Surface canvasRef={canvasRef} />
      {img ? (
        <div>
          <Text size="xs" mb={4}>
            Background removal
          </Text>
          <Slider
            min={120}
            max={240}
            value={threshold}
            onChange={setThreshold}
            label={(v) => (v < 160 ? 'Strong' : v > 210 ? 'Light' : 'Normal')}
          />
        </div>
      ) : null}
    </Stack>
  );
}
