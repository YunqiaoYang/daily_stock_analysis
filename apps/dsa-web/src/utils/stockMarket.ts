import { normalizeStockCode } from './normalizeQuery';
import type { HomeMarket } from '../types/analysis';

const CN_CODE_PATTERNS = [
  /^\d{6}$/,
  /^(SH|SZ|BJ)\d{6}$/,
  /^\d{6}\.(SH|SZ|SS|BJ)$/,
] as const;

export function detectStockMarket(code: string): Exclude<HomeMarket, 'ALL'> {
  const normalized = normalizeStockCode(code);

  if (!normalized) {
    return 'US';
  }

  if (
    normalized.startsWith('HK')
    || normalized.endsWith('.HK')
    || /^\d{5}$/.test(normalized)
  ) {
    return 'HK';
  }

  if (CN_CODE_PATTERNS.some((pattern) => pattern.test(normalized))) {
    return 'CN';
  }

  return 'US';
}

export function filterCodesByMarket(codes: string[], market: Exclude<HomeMarket, 'ALL'>): string[] {
  return codes.filter((code) => detectStockMarket(code) === market);
}

export function normalizeCodes(raw: string[]): string[] {
  return Array.from(new Set(
    raw
      .map((entry) => normalizeStockCode(entry))
      .filter((entry) => entry.length > 0),
  ));
}

export function expandStockCodeVariants(code: string): string[] {
  const normalized = normalizeStockCode(code);
  const variants = new Set<string>();

  if (!normalized) {
    return [];
  }

  variants.add(normalized);

  if (normalized.startsWith('HK') && /^\d{1,5}$/.test(normalized.slice(2))) {
    const digits = normalized.slice(2).padStart(5, '0');
    variants.add(`HK${digits}`);
    variants.add(`${digits}.HK`);
    variants.add(digits);
    return Array.from(variants);
  }

  if (/^\d{1,5}\.HK$/.test(normalized)) {
    const digits = normalized.replace('.HK', '').padStart(5, '0');
    variants.add(`HK${digits}`);
    variants.add(`${digits}.HK`);
    variants.add(digits);
    return Array.from(variants);
  }

  if (/^(SH|SZ|BJ)\d{6}$/.test(normalized)) {
    const exchange = normalized.slice(0, 2);
    const digits = normalized.slice(2);
    variants.add(digits);
    variants.add(`${digits}.${exchange === 'SS' ? 'SH' : exchange}`);
    return Array.from(variants);
  }

  const exchangeMatch = normalized.match(/^(\d{6})\.(SH|SZ|SS|BJ)$/);
  if (exchangeMatch) {
    const digits = exchangeMatch[1];
    const exchange = exchangeMatch[2] === 'SS' ? 'SH' : exchangeMatch[2];
    variants.add(digits);
    variants.add(`${exchange}${digits}`);
    variants.add(`${digits}.${exchange}`);
    return Array.from(variants);
  }

  const usMatch = normalized.match(/^([A-Z]{1,5})\.[A-Z]+$/);
  if (usMatch) {
    variants.add(usMatch[1]);
    return Array.from(variants);
  }

  if (/^[A-Z]{1,5}$/.test(normalized)) {
    variants.add(`${normalized}.US`);
  }

  return Array.from(variants);
}

export function expandCodeList(codes: string[]): string[] {
  return Array.from(new Set(codes.flatMap((code) => expandStockCodeVariants(code))));
}
