import { afterEach, describe, expect, it } from 'vitest';
import { configureTranslator, tr } from './translate';

const dict = new Map([
  ['Leave', 'बिदा'],
  ['Save', 'सुरक्षित गर्नुहोस्'],
  ['Name', 'नाम'],
]);

afterEach(() => configureTranslator({ lang: 'en' }));

describe('screen translator', () => {
  it('leaves English alone when nothing is set', () => {
    expect(tr('Leave')).toBe('Leave');
  });
  it('translates whole phrases and keeps the spaces around them', () => {
    configureTranslator({ lang: 'ne', dict });
    expect(tr('  Leave ')).toBe('  बिदा ');
    expect(tr('Unknown words')).toBe('Unknown words');
  });
  it('keeps a trailing mark such as a colon or asterisk', () => {
    configureTranslator({ lang: 'ne', dict });
    expect(tr('Name:')).toBe('नाम:');
    expect(tr('Name *')).toBe('नाम *');
  });
  it("uses the company's own words first, in English too", () => {
    configureTranslator({ lang: 'en', wording: { Leave: 'Time off' } });
    expect(tr('Leave')).toBe('Time off');
    configureTranslator({ lang: 'ne', dict, wording: { Leave: 'छुट्टी' } });
    expect(tr('Leave')).toBe('छुट्टी');
  });
  it('shows Nepali numbers when asked', () => {
    configureTranslator({ lang: 'en', numerals: 'devanagari' });
    expect(tr('12 days')).toBe('१२ days');
  });
});
