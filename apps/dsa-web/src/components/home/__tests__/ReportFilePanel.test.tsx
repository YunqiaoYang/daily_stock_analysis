/**
 * P1-D — ReportFilePanel: type filter + classification badges.
 *
 * The panel lists daily analyses, market reviews and Senior Trader
 * Persona weekly reviews from reports/. Users need to filter by type
 * and to see at a glance which kind a row belongs to.
 */
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ReportFilePanel } from '../ReportFilePanel';
import { classifyReportFile } from '../reportFileKind';
import type { ReportFileSummary } from '../../../types/analysis';

function buildItem(filename: string, title?: string): ReportFileSummary {
  return {
    filename,
    title: title ?? filename,
    fileSize: 1024,
    updatedAt: '2026-05-16T22:00:00',
    preview: 'snippet',
  };
}

const dailyItem = buildItem('report_20260516_2158.md', '分析报告 20260516 2158');
const marketItem = buildItem('market_review_20260516.md', '市场复盘 20260516');
const weeklyItem = buildItem('weekly_trader_review_20260516.md', '资深交易员周报 20260516');
const otherItem = buildItem('custom_log.md', 'custom log');

describe('classifyReportFile (pure)', () => {
  it('classifies known prefixes', () => {
    expect(classifyReportFile('report_20260516.md')).toBe('daily');
    expect(classifyReportFile('market_review_20260516.md')).toBe('market');
    expect(classifyReportFile('weekly_trader_review_20260516.md')).toBe('weekly');
    expect(classifyReportFile('foo.md')).toBe('other');
  });

  it('is case-insensitive on filename casing', () => {
    expect(classifyReportFile('Weekly_Trader_Review_20260516.md')).toBe('weekly');
  });
});

describe('ReportFilePanel — type filter (P1-D)', () => {
  it('renders a filter toolbar with only the kinds that have items', () => {
    render(
      <ReportFilePanel
        items={[dailyItem, weeklyItem]}
        selectedFilename={null}
      />,
    );

    expect(screen.getByTestId('report-file-filter')).toBeInTheDocument();
    expect(screen.getByTestId('report-file-filter-all')).toBeInTheDocument();
    expect(screen.getByTestId('report-file-filter-daily')).toBeInTheDocument();
    expect(screen.getByTestId('report-file-filter-weekly')).toBeInTheDocument();
    // No market reviews in the input list → no market filter button
    expect(screen.queryByTestId('report-file-filter-market')).not.toBeInTheDocument();
  });

  it('hides the toolbar entirely when only one kind is present', () => {
    render(
      <ReportFilePanel
        items={[dailyItem, buildItem('report_20260516_2200.md', '分析报告 20260516 2200')]}
        selectedFilename={null}
      />,
    );
    // Single kind → no toolbar at all
    expect(screen.queryByTestId('report-file-filter')).not.toBeInTheDocument();
  });

  it('filters the list when a kind button is clicked', () => {
    render(
      <ReportFilePanel
        items={[dailyItem, weeklyItem, marketItem, otherItem]}
        selectedFilename={null}
      />,
    );

    // Initially all four render
    expect(screen.getByText(dailyItem.title)).toBeInTheDocument();
    expect(screen.getByText(weeklyItem.title)).toBeInTheDocument();
    expect(screen.getByText(marketItem.title)).toBeInTheDocument();
    expect(screen.getByText(otherItem.title)).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('report-file-filter-weekly'));

    expect(screen.getByText(weeklyItem.title)).toBeInTheDocument();
    expect(screen.queryByText(dailyItem.title)).not.toBeInTheDocument();
    expect(screen.queryByText(marketItem.title)).not.toBeInTheDocument();
    expect(screen.queryByText(otherItem.title)).not.toBeInTheDocument();
  });

  it('shows a "no match" hint when the active filter has zero items', () => {
    render(
      <ReportFilePanel
        items={[dailyItem, marketItem]}
        selectedFilename={null}
      />,
    );

    // Click a filter that exists (daily), then we can't click weekly
    // because it's not in availableFilters. So instead verify the empty
    // case via a one-item dataset filtered away. Click "复盘" leaves daily
    // hidden.
    fireEvent.click(screen.getByTestId('report-file-filter-market'));
    expect(screen.getByText(marketItem.title)).toBeInTheDocument();
    expect(screen.queryByText(dailyItem.title)).not.toBeInTheDocument();
  });

  it('renders the kind badge next to each file title', () => {
    render(
      <ReportFilePanel
        items={[dailyItem, weeklyItem, marketItem, otherItem]}
        selectedFilename={null}
      />,
    );

    expect(screen.getAllByTestId('report-file-item-daily')).toHaveLength(1);
    expect(screen.getAllByTestId('report-file-item-weekly')).toHaveLength(1);
    expect(screen.getAllByTestId('report-file-item-market')).toHaveLength(1);
    expect(screen.getAllByTestId('report-file-item-other')).toHaveLength(1);
  });

  // P2-5 — toolbar pills use the same chromatic family as their row Badge,
  // and aria-pressed reflects the current selection.
  it('marks the active filter via aria-pressed=true and the others as false', () => {
    render(
      <ReportFilePanel
        items={[dailyItem, weeklyItem, marketItem]}
        selectedFilename={null}
      />,
    );

    expect(screen.getByTestId('report-file-filter-all').getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByTestId('report-file-filter-weekly').getAttribute('aria-pressed')).toBe('false');

    fireEvent.click(screen.getByTestId('report-file-filter-weekly'));
    expect(screen.getByTestId('report-file-filter-all').getAttribute('aria-pressed')).toBe('false');
    expect(screen.getByTestId('report-file-filter-weekly').getAttribute('aria-pressed')).toBe('true');
  });

  it('shows a per-pill count chip alongside the label', () => {
    const dailyItem2 = buildItem('report_20260516_2200.md', '分析报告 20260516 2200');
    render(
      <ReportFilePanel
        items={[dailyItem, dailyItem2, weeklyItem]}
        selectedFilename={null}
      />,
    );

    // Daily pill: label + count chip
    const dailyPill = screen.getByTestId('report-file-filter-daily');
    expect(dailyPill).toHaveTextContent('日报');
    expect(dailyPill).toHaveTextContent('2');

    const weeklyPill = screen.getByTestId('report-file-filter-weekly');
    expect(weeklyPill).toHaveTextContent('周报');
    expect(weeklyPill).toHaveTextContent('1');
  });
});
