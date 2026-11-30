import {
  IconAt,
  IconBriefcase,
  IconBuilding,
  IconCalendar,
  IconCheckbox,
  IconCircleDot,
  IconHash,
  IconLetterCase,
  IconNote,
  IconPaperclip,
  IconPhoto,
  IconSelector,
  IconSignature,
  IconTypography,
  IconUser,
} from '@tabler/icons-react';

/**
 * The field types HR can place, in palette order within their group. w/h are the default size as fractions of the
 * page. auto: filled in for the signer (they can still change it). image: drawn or typed by the signer, not text.
 * choices: a list of options (dropdown, radio). labelled: HR names it.
 */
export const FIELD_TYPES = {
  signature: { label: 'Signature', icon: IconSignature, w: 0.26, h: 0.065, image: true, group: 'sign', hint: 'Their signature' },
  initials: { label: 'Initials', icon: IconLetterCase, w: 0.09, h: 0.045, image: true, group: 'sign', hint: 'Their initials' },
  date: { label: 'Date signed', icon: IconCalendar, w: 0.15, h: 0.028, auto: true, group: 'sign', hint: 'The day they sign' },
  name: { label: 'Name', icon: IconUser, w: 0.24, h: 0.028, auto: true, group: 'about', hint: 'Filled in with their name' },
  email: { label: 'Email', icon: IconAt, w: 0.26, h: 0.028, auto: true, group: 'about', hint: 'Filled in with their email' },
  company: { label: 'Company', icon: IconBuilding, w: 0.26, h: 0.028, auto: true, group: 'about', hint: 'Filled in with their company' },
  title: { label: 'Job title', icon: IconBriefcase, w: 0.22, h: 0.028, auto: true, group: 'about', hint: 'Filled in with their job title' },
  text: { label: 'Text', icon: IconTypography, w: 0.24, h: 0.028, labelled: true, group: 'fill', hint: 'Something they type' },
  number: { label: 'Number', icon: IconHash, w: 0.14, h: 0.028, labelled: true, group: 'fill', hint: 'A number they type' },
  checkbox: { label: 'Checkbox', icon: IconCheckbox, w: 0.028, h: 0.02, labelled: true, group: 'fill', hint: 'A box they tick' },
  radio: { label: 'Choice', icon: IconCircleDot, w: 0.2, h: 0.028, labelled: true, choices: true, group: 'fill', hint: 'They pick one option' },
  select: { label: 'Dropdown', icon: IconSelector, w: 0.2, h: 0.028, labelled: true, choices: true, group: 'fill', hint: 'One choice from a list' },
  attachment: { label: 'Attachment', icon: IconPaperclip, w: 0.24, h: 0.03, labelled: true, group: 'fill', hint: 'A file they add, such as a citizenship copy' },
  note: { label: 'Note', icon: IconNote, w: 0.26, h: 0.04, group: 'other', hint: 'Instructions they read; nothing to fill' },
  image: { label: 'Picture', icon: IconPhoto, w: 0.16, h: 0.07, mine: true, group: 'other', hint: 'A picture you add, such as a logo or stamp' },
};

/** The palette's sections, in order. */
export const FIELD_GROUPS = [
  { key: 'sign', label: 'Signing' },
  { key: 'about', label: 'About them' },
  { key: 'fill', label: 'They fill in' },
  { key: 'other', label: 'Other' },
];

/** Field types each kind of person can be given: HR's own ("Me") are filled before sending. */
export const TYPES_FOR = {
  me: ['text', 'date', 'name', 'checkbox', 'image'],
  person: ['signature', 'initials', 'date', 'name', 'email', 'company', 'title', 'text', 'number', 'checkbox', 'radio', 'select', 'attachment', 'note'],
};

export const kindOf = (b) => b.kind ?? 'signature';

/** What a box is called in lists and on the page: its label, or the type's name. */
export const fieldName = (b) => (FIELD_TYPES[kindOf(b)]?.labelled && b.label ? b.label : FIELD_TYPES[kindOf(b)]?.label ?? 'Field');

/** A field the signer can fill (not a note to read). */
export const fillable = (b) => kindOf(b) !== 'note';

/** Name, email and date are always required; signature and initials too; the rest when HR says so. */
export const isRequired = (b) => {
  if (b.value !== undefined) return false; // HR's own fields are filled before sending
  const k = kindOf(b);
  if (k === 'note') return false;
  return FIELD_TYPES[k]?.auto || FIELD_TYPES[k]?.image ? true : b.required !== false;
};

/**
 * A new box of `kind` centred on (fx, fy), kept on the page. `from` is a saved field (its label, options, note and
 * size are used).
 */
export function newBox(kind, page, fx, fy, from = null) {
  const w = from?.w ?? FIELD_TYPES[kind].w;
  const h = from?.h ?? FIELD_TYPES[kind].h;
  const box = {
    page,
    kind,
    x: Math.min(Math.max(fx - w / 2, 0), 1 - w),
    y: Math.min(Math.max(fy - h / 2, 0), 1 - h),
    w,
    h,
  };
  if (FIELD_TYPES[kind].labelled) Object.assign(box, { label: from?.label ?? '', required: from?.required ?? true });
  if (FIELD_TYPES[kind].choices) box.options = from?.options?.length ? [...from.options] : kind === 'radio' ? ['Option 1', 'Option 2'] : ['Yes', 'No'];
  if (kind === 'note') box.note = from?.note ?? '';
  return box;
}

/** A placed box as a saved field (to place again later). */
export function asSavedField(b, name) {
  const k = kindOf(b);
  const out = { name: name.trim().slice(0, 60), kind: k, w: b.w, h: b.h };
  if (FIELD_TYPES[k].labelled) Object.assign(out, { label: (b.label ?? '').trim() || null, required: b.required !== false });
  if (FIELD_TYPES[k].choices) out.options = (b.options ?? []).map((o) => o.trim()).filter(Boolean);
  if (k === 'note') out.note = b.note ?? '';
  return out;
}

/** What the server accepts for a box (drops editor-only keys). */
export function cleanBox(b) {
  const out = { page: b.page, kind: kindOf(b), x: b.x, y: b.y, w: b.w, h: b.h };
  if (FIELD_TYPES[out.kind].labelled) {
    out.label = (b.label ?? '').trim() || null;
    out.required = b.required !== false;
  }
  if (FIELD_TYPES[out.kind].choices) out.options = (b.options ?? []).map((o) => o.trim()).filter(Boolean);
  if (out.kind === 'note') out.note = (b.note ?? '').trim();
  return out;
}

/**
 * For full-screen dialogs that fit the window: used instead of the theme's scrolling wrapper, so the header, steps
 * and footer stay put and only the dialog's own panels scroll.
 */
export function FitWindow({ children }) {
  return <div className="hj-sw-fit">{children}</div>;
}
