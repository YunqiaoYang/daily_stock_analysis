import { describe, expect, it } from 'vitest';
import { isLlmFailureValue, isReportLlmFailure } from '../llmFailure';

describe('isLlmFailureValue', () => {
  it('treats empty / null / undefined as failure', () => {
    expect(isLlmFailureValue(undefined)).toBe(true);
    expect(isLlmFailureValue(null)).toBe(true);
    expect(isLlmFailureValue('')).toBe(true);
    expect(isLlmFailureValue('   ')).toBe(true);
    expect(isLlmFailureValue('—')).toBe(true);
    expect(isLlmFailureValue('--')).toBe(true);
  });

  it('flags Chinese failure placeholders', () => {
    expect(isLlmFailureValue('待补充')).toBe(true);
    expect(isLlmFailureValue('技术指标待补充')).toBe(true);
    expect(isLlmFailureValue('未知')).toBe(true);
    expect(isLlmFailureValue('暂无结论，请重跑')).toBe(true);
    expect(isLlmFailureValue('无法判断当前趋势')).toBe(true);
    expect(isLlmFailureValue('尚未形成有效结论')).toBe(true);
  });

  it('flags English failure placeholders', () => {
    expect(isLlmFailureValue('TBD')).toBe(true);
    expect(isLlmFailureValue('Unknown')).toBe(true);
    expect(isLlmFailureValue('not available right now')).toBe(true);
    expect(isLlmFailureValue('N/A')).toBe(true);
  });

  it('accepts legitimate content', () => {
    expect(isLlmFailureValue('趋势向上，可分批买入')).toBe(false);
    expect(isLlmFailureValue('Hold position, watch 178.20')).toBe(false);
    expect(isLlmFailureValue('观察成交量后再决定')).toBe(false);
  });
});

describe('isReportLlmFailure', () => {
  it('returns true when any of the three core fields is a failure placeholder', () => {
    expect(
      isReportLlmFailure({
        analysisSummary: '趋势强势',
        operationAdvice: '待补充',
        trendPrediction: '震荡偏强',
      }),
    ).toBe(true);

    expect(
      isReportLlmFailure({
        analysisSummary: '',
        operationAdvice: '买入',
        trendPrediction: '上涨',
      }),
    ).toBe(true);
  });

  it('returns false when all three fields look valid', () => {
    expect(
      isReportLlmFailure({
        analysisSummary: '趋势强势',
        operationAdvice: '建议持有',
        trendPrediction: '震荡偏强',
      }),
    ).toBe(false);
  });
});
