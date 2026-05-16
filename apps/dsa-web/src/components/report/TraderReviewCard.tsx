import type React from 'react';
import { Badge, Card } from '../common';
import type {
  AgreementLevel,
  TradeLabel,
  TraderReviewSection,
} from '../../types/analysis';
import { isLlmFailureValue } from '../../utils/llmFailure';

interface TraderReviewCardProps {
  section?: TraderReviewSection;
}

const AGREEMENT_EMOJI: Record<AgreementLevel, string> = {
  agree: '✅',
  neutral: '⚖️',
  dissent: '⚠️',
};

const LABEL_EMOJI: Record<TradeLabel, string> = {
  good: '✅',
  neutral: '⚖️',
  bad: '⚠️',
};

// P2-1 — pair each agreement / label with a left border colour and
// subtle tinted background so the user can spot dissent / bad reviews
// without parsing emoji. Tones reuse the existing --success / --warning
// / --danger tokens so dark and light themes stay consistent.
const AGREEMENT_TONE: Record<AgreementLevel, string> = {
  agree: 'border-l-success/70 bg-success/[0.06]',
  neutral: 'border-l-white/15 bg-foreground/[0.03]',
  dissent: 'border-l-warning/70 bg-warning/[0.08]',
};

const LABEL_TONE: Record<TradeLabel, string> = {
  good: 'border-l-success/70 bg-success/[0.06]',
  neutral: 'border-l-white/15 bg-foreground/[0.03]',
  bad: 'border-l-danger/70 bg-danger/[0.08]',
};

const AGREEMENT_LABEL: Record<AgreementLevel, string> = {
  agree: '认同',
  neutral: '中立',
  dissent: '异议',
};

const LABEL_TEXT: Record<TradeLabel, string> = {
  good: '可取',
  neutral: '一般',
  bad: '失误',
};

const SectionTitle: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div className="mb-2 text-xs font-semibold uppercase tracking-[0.18em] text-muted-text">
    {children}
  </div>
);

const QuoteBlock: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div className="rounded-lg border border-white/10 bg-foreground/[0.04] p-3 text-sm leading-6 text-foreground">
    {children}
  </div>
);

/**
 * Senior Trader Persona — M4 web surface.
 *
 * Lives in the report page between ReportStrategy and ReportNews. Renders
 * nothing when the backend did not produce a review (graceful zero
 * regression on disabled accounts).
 */
export const TraderReviewCard: React.FC<TraderReviewCardProps> = ({ section }) => {
  if (!section || !section.review) {
    return null;
  }
  const { review, validation, coolDownRequired } = section;
  const coolDown = Boolean(coolDownRequired || review.coolDownMode);

  const visibleVerdict =
    review.verdictOneLine && !isLlmFailureValue(review.verdictOneLine)
      ? review.verdictOneLine
      : '';
  const visiblePortfolio =
    review.currentPortfolioReview && !isLlmFailureValue(review.currentPortfolioReview)
      ? review.currentPortfolioReview
      : '';
  const visibleStyle =
    review.styleSummaryThisPeriod && !isLlmFailureValue(review.styleSummaryThisPeriod)
      ? review.styleSummaryThisPeriod
      : '';
  const visibleAdvice =
    review.advice && !isLlmFailureValue(review.advice) ? review.advice : '';
  const visibleDissent =
    review.dissent && !isLlmFailureValue(review.dissent) ? review.dissent : '';

  const perStock = (review.perStockReviews || []).filter(
    (entry) => entry?.review && !isLlmFailureValue(entry.review),
  );
  const tradeReviews = (review.recentTradesReview || []).filter(
    (entry) => entry?.comment && !isLlmFailureValue(entry.comment),
  );
  const violations = validation?.violations || [];

  // If literally everything is empty, render nothing — same contract as
  // the markdown renderer in src/services/trader_review_renderer.py.
  const hasAnything =
    visibleVerdict ||
    visiblePortfolio ||
    visibleStyle ||
    visibleAdvice ||
    visibleDissent ||
    perStock.length > 0 ||
    tradeReviews.length > 0;
  if (!hasAnything && !coolDown) {
    return null;
  }

  return (
    <div data-testid="trader-review-card">
    <Card
      variant="bordered"
      padding="md"
      className="home-panel-card"
    >
      <div className="mb-3 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="text-xl">👨‍💼</span>
          <h3 className="text-base font-semibold text-foreground">资深交易员锐评</h3>
        </div>
        {coolDown && (
          <Badge
            variant="danger"
            glow
            data-testid="trader-cool-down-badge"
            className="text-[11px] font-semibold"
          >
            ⛔ 冷静期
          </Badge>
        )}
      </div>

      {coolDown && (
        <div className="mb-3 rounded-lg border border-l-4 border-danger/40 border-l-danger bg-danger/10 p-3 text-sm leading-6 text-foreground">
          最近一次亏损落地未满 24 小时，本次锐评切换到冷静期文案，建议暂停开新仓。
        </div>
      )}

      {visibleVerdict && (
        <div className="mb-3 text-sm leading-6 text-foreground">
          <span className="font-semibold text-foreground">一句话总评：</span>
          {visibleVerdict}
        </div>
      )}

      {visiblePortfolio && (
        <div className="mb-3">
          <SectionTitle>当前持仓</SectionTitle>
          <QuoteBlock>{visiblePortfolio}</QuoteBlock>
        </div>
      )}

      {visibleStyle && (
        <div className="mb-3">
          <SectionTitle>本期风格</SectionTitle>
          <QuoteBlock>{visibleStyle}</QuoteBlock>
        </div>
      )}

      {visibleAdvice && (
        <div className="mb-3">
          <SectionTitle>建议</SectionTitle>
          <QuoteBlock>{visibleAdvice}</QuoteBlock>
        </div>
      )}

      {visibleDissent && (
        <div className="mb-3 rounded-lg border border-l-4 border-warning/40 border-l-warning bg-warning/10 p-3 text-sm leading-6 text-foreground">
          <span className="font-semibold">⚠️ 异议：</span>
          {visibleDissent}
        </div>
      )}

      {perStock.length > 0 && (
        <div className="mb-3">
          <SectionTitle>持仓分股锐评</SectionTitle>
          <ul className="space-y-2 text-sm leading-6 text-foreground">
            {perStock.map((entry) => {
              const level = (entry.agreementLevel || 'neutral') as AgreementLevel;
              const emoji = AGREEMENT_EMOJI[level] ?? '⚖️';
              return (
                <li
                  key={entry.code}
                  className={`flex items-start gap-2 rounded-md border-l-4 px-3 py-2 ${AGREEMENT_TONE[level]}`}
                  data-testid={`trader-stock-${entry.code}`}
                  data-tone={level}
                >
                  <span aria-hidden="true">{emoji}</span>
                  <span className="flex-1">
                    <span className="font-mono font-semibold">{entry.code}</span>
                    <span className="ml-2 text-[10px] uppercase tracking-wider text-muted-text">
                      {AGREEMENT_LABEL[level]}
                    </span>
                    <span className="mt-1 block">{entry.review}</span>
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {tradeReviews.length > 0 && (
        <div className="mb-3">
          <SectionTitle>近期交易复盘</SectionTitle>
          <ul className="space-y-2 text-sm leading-6 text-foreground">
            {tradeReviews.map((entry) => {
              const label = (entry.label || 'neutral') as TradeLabel;
              const emoji = LABEL_EMOJI[label] ?? '⚖️';
              return (
                <li
                  key={entry.tradeId}
                  className={`flex items-start gap-2 rounded-md border-l-4 px-3 py-2 ${LABEL_TONE[label]}`}
                  data-testid={`trader-trade-${entry.tradeId}`}
                  data-tone={label}
                >
                  <span aria-hidden="true">{emoji}</span>
                  <span className="flex-1">
                    <span className="font-mono">trade #{entry.tradeId}</span>
                    <span className="ml-2 text-[10px] uppercase tracking-wider text-muted-text">
                      {LABEL_TEXT[label]}
                    </span>
                    <span className="mt-1 block">{entry.comment}</span>
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {violations.length > 0 && (
        <details className="mt-3 rounded-lg border border-white/10 bg-foreground/[0.04] p-3 text-xs text-muted-text">
          <summary className="cursor-pointer font-semibold">校验日志</summary>
          <ul className="mt-2 list-disc space-y-1 pl-5">
            {violations.map((violation, idx) => (
              <li key={idx}>{violation}</li>
            ))}
          </ul>
        </details>
      )}
    </Card>
    </div>
  );
};
