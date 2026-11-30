import { Alert, Center, Loader, Paper, Stack, Text } from '@mantine/core';
// The legacy build carries polyfills (Map.getOrInsertComputed, Promise.withResolvers, ...) that the modern build assumes;
// without them the viewer breaks on current Chromium, Safari and older phones.
import * as pdfjs from 'pdfjs-dist/legacy/build/pdf.min.mjs';
import workerUrl from 'pdfjs-dist/legacy/build/pdf.worker.min.mjs?url';
import { useEffect, useRef, useState } from 'react';

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

/**
 * The pages of a PDF (fetched from `url` with the session cookie, or given as `data` bytes) drawn on canvases, each with an overlay layer.
 * `overlay(pageIndex)` draws boxes over a page; `onPageClick(pageIndex, fx, fy)` gets fractions of the page from the
 * top left. Rendered with eval and scripting off, inside the app's strict Content-Security-Policy.
 */
export function PdfPages({ url, data: bytes, overlay, onPageClick, onPageDrop, maxWidth = 820, onLoaded }) {
  const [doc, setDoc] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let cancelled = false;
    let task = null;
    setDoc(null);
    setError(null);
    (async () => {
      try {
        let data;
        if (bytes) {
          data = bytes.slice();          // pdf.js takes ownership of the buffer: give it a copy
        } else {
          const res = await fetch(url, { credentials: 'include' });
          if (!res.ok) throw new Error(`The document could not be opened (${res.status}).`);
          data = new Uint8Array(await res.arrayBuffer());
        }
        task = pdfjs.getDocument({ data, isEvalSupported: false, enableXfa: false });
        const loaded = await task.promise;
        if (!cancelled) {
          setDoc(loaded);
          onLoaded?.(loaded.numPages);
        }
      } catch (e) {
        if (!cancelled) setError(e?.message || 'The document could not be opened.');
      }
    })();
    return () => {
      cancelled = true;
      // The loading task owns the document and its worker; destroying it frees both (pdf.js 4+).
      task?.destroy?.().catch?.(() => undefined);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url, bytes]);

  if (error) return <Alert color="red">{error}</Alert>;
  if (!doc)
    return (
      <Center py="xl">
        <Loader size="sm" />
      </Center>
    );
  return (
    <Stack gap="md" align="center">
      {Array.from({ length: doc.numPages }, (_, i) => (
        <PdfPage key={i} doc={doc} index={i} overlay={overlay} onPageClick={onPageClick} onPageDrop={onPageDrop} maxWidth={maxWidth} />
      ))}
    </Stack>
  );
}

function PdfPage({ doc, index, overlay, onPageClick, onPageDrop, maxWidth }) {
  const canvasRef = useRef(null);
  const wrapRef = useRef(null);
  const [size, setSize] = useState(null);

  useEffect(() => {
    let task = null;
    let cancelled = false;
    (async () => {
      const page = await doc.getPage(index + 1);
      if (cancelled) return;
      const width = Math.min(maxWidth, wrapRef.current?.parentElement?.clientWidth || maxWidth);
      const base = page.getViewport({ scale: 1 });
      const scale = width / base.width;
      const viewport = page.getViewport({ scale: scale * Math.min(window.devicePixelRatio || 1, 2) });
      const canvas = canvasRef.current;
      if (!canvas) return;
      canvas.width = Math.floor(viewport.width);
      canvas.height = Math.floor(viewport.height);
      setSize({ w: base.width * scale, h: base.height * scale });
      task = page.render({ canvas, canvasContext: canvas.getContext('2d'), viewport });
      await task.promise.catch(() => undefined);
    })();
    return () => {
      cancelled = true;
      task?.cancel?.();
    };
  }, [doc, index, maxWidth]);

  const click = (e) => {
    if (!onPageClick || !wrapRef.current || e.target.closest('[data-box]')) return;
    const r = wrapRef.current.getBoundingClientRect();
    onPageClick(index, (e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height);
  };

  // A field type dragged from the palette and dropped on the page: fractions of where it was dropped.
  const drop = (e) => {
    if (!onPageDrop || !wrapRef.current) return;
    const kind = e.dataTransfer.getData('application/x-hajiri-field');
    if (!kind) return;
    e.preventDefault();
    const r = wrapRef.current.getBoundingClientRect();
    onPageDrop(index, (e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height, kind);
  };

  return (
    <div style={{ width: '100%', display: 'flex', justifyContent: 'center' }}>
      <Paper
        ref={wrapRef}
        data-page={index}
        withBorder
        shadow="xs"
        radius={2}
        onClick={click}
        onDragOver={onPageDrop ? (e) => e.preventDefault() : undefined}
        onDrop={onPageDrop ? drop : undefined}
        style={{
          position: 'relative',
          width: size?.w ?? maxWidth,
          height: size?.h ?? maxWidth * 1.414,
          cursor: onPageClick ? 'crosshair' : 'default',
          overflow: 'hidden',
          background: '#fff',
          touchAction: 'pan-y',
        }}
      >
        <canvas ref={canvasRef} style={{ width: '100%', height: '100%', display: 'block' }} />
        <Text size="10px" c="dimmed" style={{ position: 'absolute', right: 6, bottom: 4, pointerEvents: 'none' }}>
          {index + 1} / {doc.numPages}
        </Text>
        {size && overlay ? overlay(index) : null}
      </Paper>
    </div>
  );
}

const pos = (box) => ({
  position: 'absolute',
  left: `${box.x * 100}%`,
  top: `${box.y * 100}%`,
  width: `${box.w * 100}%`,
  height: `${box.h * 100}%`,
});

/** A box over a page at fractions {x, y, w, h}, with any content (a field input, a signature preview). */
export function PageBox({ box, color, label, onClick, dashed, children, id, highlight }) {
  return (
    <div
      data-box
      id={id}
      onClick={(e) => {
        e.stopPropagation();
        onClick?.();
      }}
      title={label}
      style={{
        ...pos(box),
        border: `2px ${dashed ? 'dashed' : 'solid'} ${color}`,
        background: highlight ? `${color}33` : `${color}14`,
        boxShadow: highlight ? `0 0 0 3px ${color}55` : 'none',
        borderRadius: 4,
        cursor: onClick ? 'pointer' : 'default',
        display: 'flex',
        alignItems: 'center',
        overflow: 'hidden',
        transition: 'box-shadow 150ms, background 150ms',
      }}
    >
      {children ?? <span style={{ fontSize: 11, fontWeight: 600, color, padding: '0 4px', whiteSpace: 'nowrap' }}>{label}</span>}
    </div>
  );
}

/**
 * A box HR can drag to move and pull by its corner to resize; changes are reported as fractions of the page.
 * A click without moving calls onSelect; the × button calls onRemove.
 */
export function EditableBox({ box, color, label, icon: Icon, selected, onChange, onSelect, onRemove, id }) {
  const ref = useRef(null);
  const drag = useRef(null);

  const start = (mode) => (e) => {
    e.stopPropagation();
    e.preventDefault();
    const page = ref.current.parentElement.getBoundingClientRect();
    drag.current = { mode, page, x0: e.clientX, y0: e.clientY, box: { ...box }, moved: false };
    ref.current.setPointerCapture(e.pointerId);
  };

  const move = (e) => {
    const d = drag.current;
    if (!d) return;
    const dx = (e.clientX - d.x0) / d.page.width;
    const dy = (e.clientY - d.y0) / d.page.height;
    if (Math.abs(dx) + Math.abs(dy) > 0.002) d.moved = true;
    if (!d.moved) return;
    if (d.mode === 'move') {
      onChange({
        ...d.box,
        x: Math.min(Math.max(d.box.x + dx, 0), 1 - d.box.w),
        y: Math.min(Math.max(d.box.y + dy, 0), 1 - d.box.h),
      });
    } else {
      onChange({
        ...d.box,
        w: Math.min(Math.max(d.box.w + dx, 0.016), 1 - d.box.x),
        h: Math.min(Math.max(d.box.h + dy, 0.01), 1 - d.box.y),
      });
    }
  };

  const end = () => {
    const d = drag.current;
    drag.current = null;
    if (d && !d.moved) onSelect?.();
  };

  return (
    <div
      ref={ref}
      id={id}
      data-box
      onPointerDown={start('move')}
      onPointerMove={move}
      onPointerUp={end}
      onPointerCancel={end}
      onClick={(e) => e.stopPropagation()}
      title={`${label}: drag to move, pull the corner to resize`}
      style={{
        ...pos(box),
        // A solid tinted box with a strong left edge (the person's colour), like the big signing tools.
        border: `1px solid ${color}${selected ? '' : '80'}`,
        borderLeft: `3px solid ${color}`,
        background: `${color}${selected ? '33' : '22'}`,
        boxShadow: selected ? `0 0 0 2px ${color}55` : 'none',
        borderRadius: 3,
        cursor: 'move',
        touchAction: 'none',
        userSelect: 'none',
        display: 'flex',
        alignItems: 'center',
        overflow: 'visible',
        zIndex: selected ? 3 : 2,
      }}
    >
      <span
        style={{
          fontSize: 10.5,
          fontWeight: 600,
          color,
          padding: '0 4px',
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          display: 'inline-flex',
          alignItems: 'center',
          gap: 3,
          minWidth: 0,
        }}
      >
        {Icon ? <Icon size={12} stroke={2} style={{ flex: 'none' }} /> : null}
        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{label}</span>
      </span>
      <button
        type="button"
        aria-label="Remove field"
        onPointerDown={(e) => e.stopPropagation()}
        onClick={(e) => {
          e.stopPropagation();
          onRemove?.();
        }}
        style={{
          position: 'absolute',
          top: -9,
          right: -9,
          width: 18,
          height: 18,
          borderRadius: 9,
          border: 'none',
          background: color,
          color: '#fff',
          fontSize: 12,
          lineHeight: '18px',
          cursor: 'pointer',
          padding: 0,
        }}
      >
        ×
      </button>
      <div
        onPointerDown={start('resize')}
        style={{
          position: 'absolute',
          right: -5,
          bottom: -5,
          width: 12,
          height: 12,
          borderRadius: 3,
          background: color,
          cursor: 'nwse-resize',
          touchAction: 'none',
        }}
      />
    </div>
  );
}
