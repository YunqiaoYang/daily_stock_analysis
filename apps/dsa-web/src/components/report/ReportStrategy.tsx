import type React from 'react';
import type { ReportLanguage, ReportStrategy as ReportStrategyType } from '../../types/analysis';
import { Badge, Card } from '../common';
import { DashboardPanelHeader } from '../dashboard';
import { getReportText, normalizeReportLanguage } from '../../utils/reportLanguage';
import {
  isLlmFailureValue,
  REPORT_FAILURE_LABEL_EN,
  REPORT_FAILURE_LABEL_ZH,
} from '../../utils/llmFailure';

interface ReportStrategyProps {
  strategy?: ReportStrategyType;
  language?: ReportLanguage;
}

interface StrategyItemProps {
  label: string;
  value?: string;
  tone: string;
}

const StrategyItem: React.FC<StrategyItemProps> = ({
  label,
  value,
  tone,
}) => {
  const isFailure = isLlmFailureValue(value);
  return (
    <div className="home-subpanel home-strategy-card p-3" style={{ ['--home-strategy-tone' as string]: `var(${tone})` }}>
      <div className="flex flex-col">
        <span className="home-strategy-label mb-0.5 text-xs">{label}</span>
        <span
          className={`home-strategy-value text-lg font-bold font-mono${isFailure ? ' text-danger' : ''}`}
          data-testid={`strategy-value-${label}`}
          style={!value || isFailure ? { color: 'var(--home-strategy-stop)' } : undefined}
        >
          {isFailure ? (value && value.trim() ? value : '—') : value}
        </span>
      </div>
      <div
        className="absolute bottom-0 left-0 right-0 h-0.5"
        style={{ background: `linear-gradient(90deg, transparent, var(${tone}), transparent)` }}
      />
    </div>
  );
};

/**
 * 策略点位区组件 - 终端风格
 */
export const ReportStrategy: React.FC<ReportStrategyProps> = ({ strategy, language = 'zh' }) => {
  if (!strategy) {
    return null;
  }

  const reportLanguage = normalizeReportLanguage(language);
  const text = getReportText(reportLanguage);

  const strategyHasFailure = [
    strategy.idealBuy,
    strategy.secondaryBuy,
    strategy.stopLoss,
    strategy.takeProfit,
  ].some((v) => isLlmFailureValue(v));
  const failureLabel = reportLanguage === 'en' ? REPORT_FAILURE_LABEL_EN : REPORT_FAILURE_LABEL_ZH;

  const strategyItems = [
    {
      label: text.idealBuy,
      value: strategy.idealBuy,
      tone: '--home-strategy-buy',
    },
    {
      label: text.secondaryBuy,
      value: strategy.secondaryBuy,
      tone: '--home-strategy-secondary',
    },
    {
      label: text.stopLoss,
      value: strategy.stopLoss,
      tone: '--home-strategy-stop',
    },
    {
      label: text.takeProfit,
      value: strategy.takeProfit,
      tone: '--home-strategy-take',
    },
  ];
  const strategyReasons = [
    {
      label: text.idealBuyReason,
      value: strategy.idealBuyReason,
    },
    {
      label: text.secondaryBuyReason,
      value: strategy.secondaryBuyReason,
    },
    {
      label: text.stopLossReason,
      value: strategy.stopLossReason,
    },
    {
      label: text.takeProfitReason,
      value: strategy.takeProfitReason,
    },
    {
      label: text.decisionReason,
      value: strategy.decisionReason,
    },
  ].filter((item) => Boolean(item.value));
  const positionStrategyItems = [
    {
      label: text.suggestedPosition,
      value: strategy.positionStrategy?.suggestedPosition,
    },
    {
      label: text.entryPlan,
      value: strategy.positionStrategy?.entryPlan,
    },
    {
      label: text.riskControl,
      value: strategy.positionStrategy?.riskControl,
    },
  ].filter((item) => Boolean(item.value));
  const decisionProcess = (strategy.decisionProcess || []).filter(Boolean);
  const actionChecklist = (strategy.actionChecklist || []).filter(Boolean);

  return (
    <Card variant="bordered" padding="md" className="home-panel-card">
      <DashboardPanelHeader
        eyebrow={text.strategyPoints}
        title={text.sniperLevels}
        className="mb-3"
      />
      {strategyHasFailure && (
        <div className="mb-3">
          <Badge
            variant="danger"
            glow
            data-testid="strategy-llm-failure-badge"
            className="text-[11px] font-semibold"
          >
            {failureLabel}
          </Badge>
        </div>
      )}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {strategyItems.map((item) => (
          <StrategyItem key={item.label} {...item} />
        ))}
      </div>
      {strategyReasons.length > 0 ? (
        <div className="mt-4 rounded-lg border border-white/10 bg-black/10 p-4">
          <div className="mb-3 text-xs font-semibold uppercase tracking-[0.24em] text-[var(--text-muted-text)]">
            {text.levelRationale}
          </div>
          <div className="space-y-2">
            {strategyReasons.map((item) => (
              <div key={item.label} className="text-sm leading-6 text-[var(--text-primary)]">
                <span className="font-semibold text-[var(--text-secondary)]">{item.label}:</span>{' '}
                <span>{item.value}</span>
              </div>
            ))}
          </div>
        </div>
      ) : null}
      {decisionProcess.length > 0 ? (
        <div className="mt-3 rounded-lg border border-white/10 bg-black/10 p-4">
          <div className="mb-3 text-xs font-semibold uppercase tracking-[0.24em] text-[var(--text-muted-text)]">
            {text.decisionProcess}
          </div>
          <ol className="space-y-2 text-sm leading-6 text-[var(--text-primary)]">
            {decisionProcess.map((item, index) => (
              <li key={`${index}-${item}`} className="flex gap-2">
                <span className="font-mono text-[var(--text-muted-text)]">{index + 1}.</span>
                <span>{item}</span>
              </li>
            ))}
          </ol>
        </div>
      ) : null}
      {positionStrategyItems.length > 0 ? (
        <div className="mt-3 rounded-lg border border-white/10 bg-black/10 p-4">
          <div className="mb-3 text-xs font-semibold uppercase tracking-[0.24em] text-[var(--text-muted-text)]">
            {text.positionStrategy}
          </div>
          <div className="space-y-2">
            {positionStrategyItems.map((item) => (
              <div key={item.label} className="text-sm leading-6 text-[var(--text-primary)]">
                <span className="font-semibold text-[var(--text-secondary)]">{item.label}:</span>{' '}
                <span>{item.value}</span>
              </div>
            ))}
          </div>
        </div>
      ) : null}
      {actionChecklist.length > 0 ? (
        <div className="mt-3 rounded-lg border border-white/10 bg-black/10 p-4">
          <div className="mb-3 text-xs font-semibold uppercase tracking-[0.24em] text-[var(--text-muted-text)]">
            {text.actionChecklist}
          </div>
          <ul className="space-y-2 text-sm leading-6 text-[var(--text-primary)]">
            {actionChecklist.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {strategy.buyPointSource ? (
        <div className="mt-3 flex items-center gap-2 text-xs">
          <span className="text-[var(--text-muted-text)]">{text.buyPointSource}:</span>
          <span className="home-accent-chip px-2 py-0.5 text-xs font-medium">
            {strategy.buyPointSource === 'algorithm' && text.buyPointSourceAlgorithm}
            {strategy.buyPointSource === 'llm' && text.buyPointSourceLlm}
            {strategy.buyPointSource === 'hybrid' && text.buyPointSourceHybrid}
            {!['algorithm', 'llm', 'hybrid'].includes(strategy.buyPointSource) && strategy.buyPointSource}
          </span>
        </div>
      ) : null}
      {strategy.devilAdvocate && (
        strategy.devilAdvocate.technicalRisks || strategy.devilAdvocate.fundamentalRisks || strategy.devilAdvocate.sentimentRisks
      ) ? (
        <details className="mt-3 rounded-lg border border-white/10 bg-black/10 p-4">
          <summary className="cursor-pointer text-xs font-semibold uppercase tracking-[0.24em] text-[var(--text-muted-text)]">
            {text.devilAdvocateHeading}
          </summary>
          <div className="mt-3 space-y-2 text-sm leading-6 text-[var(--text-primary)]">
            {strategy.devilAdvocate.technicalRisks ? (
              <div>
                <span className="font-semibold text-[var(--text-secondary)]">{text.technicalRisks}:</span>{' '}
                <span>{strategy.devilAdvocate.technicalRisks}</span>
              </div>
            ) : null}
            {strategy.devilAdvocate.fundamentalRisks ? (
              <div>
                <span className="font-semibold text-[var(--text-secondary)]">{text.fundamentalRisks}:</span>{' '}
                <span>{strategy.devilAdvocate.fundamentalRisks}</span>
              </div>
            ) : null}
            {strategy.devilAdvocate.sentimentRisks ? (
              <div>
                <span className="font-semibold text-[var(--text-secondary)]">{text.sentimentRisks}:</span>{' '}
                <span>{strategy.devilAdvocate.sentimentRisks}</span>
              </div>
            ) : null}
          </div>
        </details>
      ) : null}
    </Card>
  );
};
