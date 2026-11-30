import {
  IconAt,
  IconCalendar,
  IconCheckbox,
  IconHash,
  IconPhoto,
  IconLetterCase,
  IconSelector,
  IconSignature,
  IconTypography,
  IconUser,
} from '@tabler/icons-react';

/**
 * The field types HR can place, in palette order. w/h are the default size as fractions of the page.
 * auto: filled in for the signer (they can still change it). image: drawn or typed by the signer, not text.
 */
export const FIELD_TYPES = {
  signature: { label: 'Signature', icon: IconSignature, w: 0.26, h: 0.065, image: true, hint: 'Their signature' },
  initials: { label: 'Initials', icon: IconLetterCase, w: 0.09, h: 0.045, image: true, hint: 'Their initials' },
  name: { label: 'Name', icon: IconUser, w: 0.24, h: 0.028, auto: true, hint: 'Filled in with their name' },
  email: { label: 'Email', icon: IconAt, w: 0.26, h: 0.028, auto: true, hint: 'Filled in with their email' },
  date: { label: 'Date', icon: IconCalendar, w: 0.15, h: 0.028, auto: true, hint: 'The day they sign' },
  text: { label: 'Text', icon: IconTypography, w: 0.24, h: 0.028, labelled: true, hint: 'Something they type' },
  number: { label: 'Number', icon: IconHash, w: 0.14, h: 0.028, labelled: true, hint: 'A number they type' },
  checkbox: { label: 'Checkbox', icon: IconCheckbox, w: 0.028, h: 0.02, labelled: true, hint: 'A box they tick' },
  select: { label: 'Dropdown', icon: IconSelector, w: 0.2, h: 0.028, labelled: true, hint: 'One choice from a list' },
  image: { label: 'Picture', icon: IconPhoto, w: 0.16, h: 0.07, mine: true, hint: 'A picture you add, such as a logo or stamp' },
};

/** Field types each kind of person can be given: HR's own ("Me") are filled before sending. */
export const TYPES_FOR = {
  me: ['text', 'date', 'name', 'checkbox', 'image'],
  person: ['signature', 'initials', 'name', 'email', 'date', 'text', 'number', 'checkbox', 'select'],
};

export const kindOf = (b) => b.kind ?? 'signature';

/** What a box is called in lists and on the page: its label, or the type's name. */
export const fieldName = (b) => (FIELD_TYPES[kindOf(b)]?.labelled && b.label ? b.label : FIELD_TYPES[kindOf(b)]?.label ?? 'Field');

/** Name, email and date are always required; signature and initials too; the rest when HR says so. */
export const isRequired = (b) => {
  if (b.value !== undefined) return false; // HR's own fields are filled before sending
  const k = kindOf(b);
  return FIELD_TYPES[k]?.auto || FIELD_TYPES[k]?.image ? true : b.required !== false;
};

/** A new box of `kind` centred on (fx, fy), kept on the page. */
export function newBox(kind, page, fx, fy) {
  const { w, h } = FIELD_TYPES[kind];
  const box = {
    page,
    kind,
    x: Math.min(Math.max(fx - w / 2, 0), 1 - w),
    y: Math.min(Math.max(fy - h / 2, 0), 1 - h),
    w,
    h,
  };
  if (FIELD_TYPES[kind].labelled) Object.assign(box, { label: '', required: true });
  if (kind === 'select') box.options = ['Yes', 'No'];
  return box;
}

/** What the server accepts for a box (drops editor-only keys). */
export function cleanBox(b) {
  const out = { page: b.page, kind: kindOf(b), x: b.x, y: b.y, w: b.w, h: b.h };
  if (FIELD_TYPES[out.kind].labelled) {
    out.label = (b.label ?? '').trim() || null;
    out.required = b.required !== false;
  }
  if (out.kind === 'select') out.options = (b.options ?? []).map((o) => o.trim()).filter(Boolean);
  return out;
}

/**
 * For full-screen dialogs that fit the window: used instead of the theme's scrolling wrapper, so the header, steps
 * and footer stay put and only the dialog's own panels scroll.
 */
export function FitWindow({ children }) {
  return <div className="hj-sw-fit">{children}</div>;
}
