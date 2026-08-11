const STORAGE_KEY = 'geo_publish_preset_v1';

export interface PublishPreset {
  version: 1;
  savedAt: string;
  selected: string[];
  accounts: Record<string, number | null | undefined>;
  targets: Record<string, Record<string, unknown>>;
}

export function loadPublishPreset(): PublishPreset | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const data = JSON.parse(raw) as PublishPreset;
    if (data?.version !== 1 || !Array.isArray(data.selected)) return null;
    return data;
  } catch {
    return null;
  }
}

export function savePublishPreset(preset: Omit<PublishPreset, 'version' | 'savedAt'>): PublishPreset {
  const stored: PublishPreset = {
    version: 1,
    savedAt: new Date().toISOString(),
    selected: preset.selected,
    accounts: preset.accounts ?? {},
    targets: preset.targets ?? {},
  };
  localStorage.setItem(STORAGE_KEY, JSON.stringify(stored));
  return stored;
}

export function clearPublishPreset(): void {
  localStorage.removeItem(STORAGE_KEY);
}

export function formatPresetTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleString();
}
