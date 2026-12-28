import { writeFileSync } from 'node:fs';

const locale = 'en';
const codes = Intl.supportedValuesOf('currency');
const currencies = Object.fromEntries(codes.map(currency => {
  const part = (currencyDisplay, count) => new Intl.NumberFormat(locale, {
    style: 'currency', currency, currencyDisplay, minimumFractionDigits: 0, maximumFractionDigits: 0,
  }).formatToParts(count).find(item => item.type === 'currency').value.replace(/[\u2013\u2014]/g, '-');

  return [currency, {
    one: part('name', 1),
    other: part('name', 2),
    symbol: part('symbol', 1),
  }];
}));

const output = new URL('../../backend/services/agent/evidence/data/currency_forms_en.json', import.meta.url);
const { icu, cldr } = process.versions;
writeFileSync(output, JSON.stringify({ icu, cldr, currencies }, null, 2) + '\n');
