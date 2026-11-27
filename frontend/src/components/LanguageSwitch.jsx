import { SegmentedControl } from '@mantine/core';
import { useLanguage } from './LanguageProvider';

/** English | नेपाली. Its own labels are never translated, so each language is always findable by its own name. */
export function LanguageSwitch({ size = 'xs', fullWidth = false }) {
  const { lang, setLang, canChoose } = useLanguage();
  if (!canChoose) return null;
  return (
    <SegmentedControl
      translate="no"
      className="hj-no-translate"
      size={size}
      fullWidth={fullWidth}
      value={lang}
      onChange={setLang}
      aria-label="Language / भाषा"
      data={[
        { value: 'en', label: 'English' },
        { value: 'ne', label: 'नेपाली' },
      ]}
    />
  );
}
