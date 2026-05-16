/**
 * P1-D — pure classifier for report filenames. Kept in a standalone
 * module (not co-located with ReportFilePanel) so react-refresh can
 * keep the panel hot-reloading without re-mounting on edits to the
 * classifier.
 */

export type ReportFileKind = 'daily' | 'market' | 'weekly' | 'other';

export function classifyReportFile(filename: string): ReportFileKind {
  const lower = filename.toLowerCase();
  if (lower.startsWith('weekly_trader_review_')) return 'weekly';
  if (lower.startsWith('market_review_')) return 'market';
  if (lower.startsWith('report_')) return 'daily';
  return 'other';
}
