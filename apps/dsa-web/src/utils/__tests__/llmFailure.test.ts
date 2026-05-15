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

  it('does not flag long analyses that contain placeholder substrings', () => {
    // Regression mirror of Python test_long_analysis_text_with_placeholder_substring_is_not_failure.
    // Long zh analysis_summary containing "调整尚未结束" must not trip the
    // check (was MRAM 2026-05-16 02:35 false positive in the markdown
    // renderer).
    const longZh =
      'MRAM近期受AI概念驱动，股价从$12区域暴力拉升至$51.5高点，短期涨幅巨大。' +
      '目前处于高位回调阶段，最新收盘价$38.17已跌破MA5（$40.83），显示短线由强转弱。' +
      '技术指标上，RSI严重超买，MACD红柱缩短，表明调整尚未结束。然而，中长期均线' +
      '（MA10/MA20）仍保持陡峭上行，构成强力支撑。';
    expect(isLlmFailureValue(longZh)).toBe(false);

    const longEn =
      "Apple's Q4 outlook remains constructive: iPhone shipments topped " +
      'expectations, services margins expanded, and any unknown impact from ' +
      'Vision Pro is small relative to consensus. We see continued multi-year ' +
      'compounding from the install base.';
    expect(isLlmFailureValue(longEn)).toBe(false);
  });

  it('still catches a padded pure-placeholder string', () => {
    expect(isLlmFailureValue('   待补充   ')).toBe(true);
    expect(isLlmFailureValue('待补充' + ' '.repeat(100))).toBe(true);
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
