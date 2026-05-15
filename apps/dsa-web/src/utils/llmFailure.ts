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
 * 短字段（operation_advice / one_sentence ≤ ~30 字）可以靠子串匹配判定，
 * 长文本字段（analysis_summary 经常 100+ 字）需要避免误伤包含
 * "尚未"、"unknown" 这类关键词的合法分析。超过此长度时只接受整段就是
 * placeholder 的情况。Python twin 见 src/utils/llm_failure.py。
 */
const SUBSTRING_MATCH_MAX_LEN = 24;

/**
 * 检查单个文本字段是否属于 LLM 失败占位。
 * - undefined/null/空白 → true
 * - 短字符串命中占位 token → true
 * - 长字符串（> 24 字）仅当**整段就是** token 时 → true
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

  if (trimmed.length <= SUBSTRING_MATCH_MAX_LEN) {
    if (FAILURE_TOKENS_EN.some((token) => lowered.includes(token))) {
      return true;
    }
    return FAILURE_TOKENS_ZH.some((token) => trimmed.includes(token));
  }

  // Long field — only flag when the whole trimmed string matches one of the
  // placeholder tokens. Avoids false positives like
  // "调整尚未结束" / "any unknown impact" inside a 200+ char analysis.
  if (FAILURE_TOKENS_EN.includes(lowered)) {
    return true;
  }
  return FAILURE_TOKENS_ZH.includes(trimmed);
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
