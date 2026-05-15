/**
 * P0-1 LLM 失败可见性工具
 *
 * 检测 LLM 输出中表示"未生成结论"的占位文案（"待补充" / "未知" /
 * "暂无" / 空字符串等），用于前端强制显示"决策未生成 · 请重跑"。
 */

const FAILURE_TOKENS_ZH = [
  '待补充',
  '待定',
  '未知',
  '未生成',
  '暂无结论',
  '暂未给出',
  '无法判断',
  '无法给出',
  '尚未',
  '请重新',
  '请重跑',
];

const FAILURE_TOKENS_EN = [
  'tbd',
  'todo',
  'pending',
  'unknown',
  'not available',
  'n/a',
  'no data',
  'no conclusion',
];

/**
 * 检查单个文本字段是否属于 LLM 失败占位。
 * - undefined/null/空白 → true
 * - 命中失败占位 token → true
 */
export const isLlmFailureValue = (value?: string | null): boolean => {
  if (value === null || value === undefined) {
    return true;
  }
  const trimmed = value.trim();
  if (!trimmed) {
    return true;
  }
  if (trimmed === '—' || trimmed === '-' || trimmed === '--') {
    return true;
  }
  const lowered = trimmed.toLowerCase();
  if (FAILURE_TOKENS_EN.some((token) => lowered.includes(token))) {
    return true;
  }
  return FAILURE_TOKENS_ZH.some((token) => trimmed.includes(token));
};

export interface ReportFailureSignal {
  analysisSummary?: string | null;
  operationAdvice?: string | null;
  trendPrediction?: string | null;
}

/**
 * 判断整份报告是否处于"决策未生成"状态：
 * 三个核心结论字段（结论摘要/操作建议/趋势预测）中任一为失败占位即视为失败。
 */
export const isReportLlmFailure = (signal: ReportFailureSignal): boolean => {
  return (
    isLlmFailureValue(signal.analysisSummary) ||
    isLlmFailureValue(signal.operationAdvice) ||
    isLlmFailureValue(signal.trendPrediction)
  );
};

export const REPORT_FAILURE_LABEL_ZH = '决策未生成 · 请重跑';
export const REPORT_FAILURE_LABEL_EN = 'Decision missing · please rerun';
