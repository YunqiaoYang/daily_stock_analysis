/**
 * Per-list batch selection persistence helpers for the HomePage drawer.
 *
 * Keyed by stock list id (e.g. 'all', 'watch', 'cn', 'custom:abc123',
 * 'futu:<group>'); each value is the user's curated subset of stock codes
 * they last submitted for that list. We keep the data flat in localStorage
 * so it survives reloads without coupling to the store.
 */

const STORAGE_KEY = 'dsa.home.batch-selection.v1';

export const BATCH_SELECTION_STORAGE_KEY = STORAGE_KEY;

function safeRead(): Record<string, string[]> {
  if (typeof localStorage === 'undefined') return {};
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      return {};
    }
    const map: Record<string, string[]> = {};
    for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
      if (Array.isArray(value)) {
        map[key] = value.filter((v): v is string => typeof v === 'string');
      }
    }
    return map;
  } catch {
    return {};
  }
}

function safeWrite(map: Record<string, string[]>): void {
  if (typeof localStorage === 'undefined') return;
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(map));
  } catch {
    /* ignore storage failures */
  }
}

/** Read the persisted selection for a specific list. */
export function readBatchSelectionFor(listId: string): string[] | undefined {
  return safeRead()[listId];
}

/** Persist the user's curated selection for a specific list. */
export function persistBatchSelectionFor(listId: string, codes: string[]): void {
  const map = safeRead();
  map[listId] = codes;
  safeWrite(map);
}
