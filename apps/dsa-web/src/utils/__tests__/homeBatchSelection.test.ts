import { beforeEach, describe, expect, it } from 'vitest';
import {
  BATCH_SELECTION_STORAGE_KEY,
  persistBatchSelectionFor,
  readBatchSelectionFor,
} from '../homeBatchSelection';

describe('homeBatchSelection persistence', () => {
  beforeEach(() => {
    localStorage.removeItem(BATCH_SELECTION_STORAGE_KEY);
  });

  it('returns undefined when no selection has been stored', () => {
    expect(readBatchSelectionFor('watch')).toBeUndefined();
  });

  it('round-trips a list-keyed selection', () => {
    persistBatchSelectionFor('watch', ['AAPL', 'NVDA']);
    expect(readBatchSelectionFor('watch')).toEqual(['AAPL', 'NVDA']);
  });

  it('keeps selections for different lists isolated', () => {
    persistBatchSelectionFor('cn', ['600519']);
    persistBatchSelectionFor('hk', ['00700']);
    expect(readBatchSelectionFor('cn')).toEqual(['600519']);
    expect(readBatchSelectionFor('hk')).toEqual(['00700']);
  });

  it('persists an empty selection so "clear all" survives reload', () => {
    persistBatchSelectionFor('us', ['AAPL']);
    persistBatchSelectionFor('us', []);
    expect(readBatchSelectionFor('us')).toEqual([]);
  });

  it('ignores corrupt JSON in storage and returns no selection', () => {
    localStorage.setItem(BATCH_SELECTION_STORAGE_KEY, '{not json');
    expect(readBatchSelectionFor('watch')).toBeUndefined();
  });

  it('ignores non-object storage payloads', () => {
    localStorage.setItem(BATCH_SELECTION_STORAGE_KEY, JSON.stringify(['oops']));
    expect(readBatchSelectionFor('watch')).toBeUndefined();
  });

  it('drops non-string entries within a stored array', () => {
    localStorage.setItem(
      BATCH_SELECTION_STORAGE_KEY,
      JSON.stringify({ watch: ['AAPL', 42, null, 'NVDA'] }),
    );
    expect(readBatchSelectionFor('watch')).toEqual(['AAPL', 'NVDA']);
  });
});
