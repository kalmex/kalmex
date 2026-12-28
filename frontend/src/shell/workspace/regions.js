// Where a business is: its country, its time zone (a country with several zones lists each one), and
// what follows from them: the locale used for dates, numbers and money, the currency and the clock.
// Country and city names are never written here: screens show them with Intl.DisplayNames and the
// translation file (zone.<zone>) in the person's own language.
//
//   REGIONS[code]            { locale, currency, timeZone }   the country's main zone (kept for formats)
//   ZONES[code]              every zone of the country, the main one first
//   regionFor(code)          the region settings of a country code (unknown codes: the default country)
//   zoneRows()               [{ key, country, zone, currency }] one row per country and zone, for the list
//   placeOf(country, zone)   the row that matches a saved country and zone (zone first, then the country)
//   guessCountry(hints)      the person's country from the browser: time zone first, then language
//   guessZone(hints)         the browser's own time zone when it is one of the zones here, else the country's
//   countryZones(code)       the zones to choose from in a country (one per different clock, east to west)
//   mainZone(code)           the one a country starts with: where most of it lives, never just the easternmost
//   resolvePlace(country, zone)  a saved country and zone as { country, zone }: old spellings and folded zones mapped
//   zoneLabel(zone, ...)     a zone in plain words: "New York (Eastern)"
//   currencyOf(code)         the currency a country defaults to when this table knows it, else ''

// Every country (ISO 3166) with its time zones (IANA) from the tz database (zone.tab, 2026a+), listing one
// zone for each different clock the country has today (zones that keep the same time all year as another
// are folded into it, see SAME_CLOCK), east to west. Countries without a zone are left out. Generated once;
// names are never written here: screens show them with Intl.DisplayNames in the person's language.
import { browserZone, usableZone } from '../../lib/zone.js'

export const COUNTRY_ZONES = Object.freeze({
  AD: ['Europe/Andorra'],
  AE: ['Asia/Dubai'],
  AF: ['Asia/Kabul'],
  AG: ['America/Antigua'],
  AI: ['America/Anguilla'],
  AL: ['Europe/Tirane'],
  AM: ['Asia/Yerevan'],
  AO: ['Africa/Luanda'],
  AQ: ['Antarctica/McMurdo', 'Antarctica/DumontDUrville', 'Antarctica/Casey', 'Antarctica/Davis', 'Antarctica/Mawson', 'Antarctica/Syowa', 'Antarctica/Troll', 'Antarctica/Palmer'],
  AR: ['America/Argentina/Buenos_Aires'],
  AS: ['Pacific/Pago_Pago'],
  AT: ['Europe/Vienna'],
  AU: ['Australia/Lord_Howe', 'Australia/Sydney', 'Australia/Adelaide', 'Australia/Brisbane', 'Australia/Darwin', 'Australia/Eucla', 'Australia/Perth'],
  AW: ['America/Aruba'],
  AX: ['Europe/Mariehamn'],
  AZ: ['Asia/Baku'],
  BA: ['Europe/Sarajevo'],
  BB: ['America/Barbados'],
  BD: ['Asia/Dhaka'],
  BE: ['Europe/Brussels'],
  BF: ['Africa/Ouagadougou'],
  BG: ['Europe/Sofia'],
  BH: ['Asia/Bahrain'],
  BI: ['Africa/Bujumbura'],
  BJ: ['Africa/Porto-Novo'],
  BL: ['America/St_Barthelemy'],
  BM: ['Atlantic/Bermuda'],
  BN: ['Asia/Brunei'],
  BO: ['America/La_Paz'],
  BQ: ['America/Kralendijk'],
  BR: ['America/Noronha', 'America/Sao_Paulo', 'America/Manaus', 'America/Eirunepe'],
  BS: ['America/Nassau'],
  BT: ['Asia/Thimphu'],
  BW: ['Africa/Gaborone'],
  BY: ['Europe/Minsk'],
  BZ: ['America/Belize'],
  CA: ['America/St_Johns', 'America/Halifax', 'America/Blanc-Sablon', 'America/Toronto', 'America/Atikokan', 'America/Winnipeg', 'America/Resolute', 'America/Regina', 'America/Edmonton', 'America/Cambridge_Bay', 'America/Creston', 'America/Vancouver'],
  CC: ['Indian/Cocos'],
  CD: ['Africa/Lubumbashi', 'Africa/Kinshasa'],
  CF: ['Africa/Bangui'],
  CG: ['Africa/Brazzaville'],
  CH: ['Europe/Zurich'],
  CI: ['Africa/Abidjan'],
  CK: ['Pacific/Rarotonga'],
  CL: ['America/Coyhaique', 'America/Santiago', 'Pacific/Easter'],
  CM: ['Africa/Douala'],
  CN: ['Asia/Shanghai', 'Asia/Urumqi'],
  CO: ['America/Bogota'],
  CR: ['America/Costa_Rica'],
  CU: ['America/Havana'],
  CV: ['Atlantic/Cape_Verde'],
  CW: ['America/Curacao'],
  CX: ['Indian/Christmas'],
  CY: ['Asia/Nicosia'],
  CZ: ['Europe/Prague'],
  DE: ['Europe/Berlin'],
  DJ: ['Africa/Djibouti'],
  DK: ['Europe/Copenhagen'],
  DM: ['America/Dominica'],
  DO: ['America/Santo_Domingo'],
  DZ: ['Africa/Algiers'],
  EC: ['America/Guayaquil', 'Pacific/Galapagos'],
  EE: ['Europe/Tallinn'],
  EG: ['Africa/Cairo'],
  EH: ['Africa/El_Aaiun'],
  ER: ['Africa/Asmara'],
  ES: ['Europe/Madrid', 'Atlantic/Canary'],
  ET: ['Africa/Addis_Ababa'],
  FI: ['Europe/Helsinki'],
  FJ: ['Pacific/Fiji'],
  FK: ['Atlantic/Stanley'],
  FM: ['Pacific/Pohnpei', 'Pacific/Chuuk'],
  FO: ['Atlantic/Faroe'],
  FR: ['Europe/Paris'],
  GA: ['Africa/Libreville'],
  GB: ['Europe/London'],
  GD: ['America/Grenada'],
  GE: ['Asia/Tbilisi'],
  GF: ['America/Cayenne'],
  GG: ['Europe/Guernsey'],
  GH: ['Africa/Accra'],
  GI: ['Europe/Gibraltar'],
  GL: ['America/Danmarkshavn', 'America/Nuuk', 'America/Thule'],
  GM: ['Africa/Banjul'],
  GN: ['Africa/Conakry'],
  GP: ['America/Guadeloupe'],
  GQ: ['Africa/Malabo'],
  GR: ['Europe/Athens'],
  GS: ['Atlantic/South_Georgia'],
  GT: ['America/Guatemala'],
  GU: ['Pacific/Guam'],
  GW: ['Africa/Bissau'],
  GY: ['America/Guyana'],
  HK: ['Asia/Hong_Kong'],
  HN: ['America/Tegucigalpa'],
  HR: ['Europe/Zagreb'],
  HT: ['America/Port-au-Prince'],
  HU: ['Europe/Budapest'],
  ID: ['Asia/Jayapura', 'Asia/Makassar', 'Asia/Jakarta'],
  IE: ['Europe/Dublin'],
  IL: ['Asia/Jerusalem'],
  IM: ['Europe/Isle_of_Man'],
  IN: ['Asia/Kolkata'],
  IO: ['Indian/Chagos'],
  IQ: ['Asia/Baghdad'],
  IR: ['Asia/Tehran'],
  IS: ['Atlantic/Reykjavik'],
  IT: ['Europe/Rome'],
  JE: ['Europe/Jersey'],
  JM: ['America/Jamaica'],
  JO: ['Asia/Amman'],
  JP: ['Asia/Tokyo'],
  KE: ['Africa/Nairobi'],
  KG: ['Asia/Bishkek'],
  KH: ['Asia/Phnom_Penh'],
  KI: ['Pacific/Kiritimati', 'Pacific/Kanton', 'Pacific/Tarawa'],
  KM: ['Indian/Comoro'],
  KN: ['America/St_Kitts'],
  KP: ['Asia/Pyongyang'],
  KR: ['Asia/Seoul'],
  KW: ['Asia/Kuwait'],
  KY: ['America/Cayman'],
  KZ: ['Asia/Almaty'],
  LA: ['Asia/Vientiane'],
  LB: ['Asia/Beirut'],
  LC: ['America/St_Lucia'],
  LI: ['Europe/Vaduz'],
  LK: ['Asia/Colombo'],
  LR: ['Africa/Monrovia'],
  LS: ['Africa/Maseru'],
  LT: ['Europe/Vilnius'],
  LU: ['Europe/Luxembourg'],
  LV: ['Europe/Riga'],
  LY: ['Africa/Tripoli'],
  MA: ['Africa/Casablanca'],
  MC: ['Europe/Monaco'],
  MD: ['Europe/Chisinau'],
  ME: ['Europe/Podgorica'],
  MF: ['America/Marigot'],
  MG: ['Indian/Antananarivo'],
  MH: ['Pacific/Majuro'],
  MK: ['Europe/Skopje'],
  ML: ['Africa/Bamako'],
  MM: ['Asia/Yangon'],
  MN: ['Asia/Ulaanbaatar', 'Asia/Hovd'],
  MO: ['Asia/Macau'],
  MP: ['Pacific/Saipan'],
  MQ: ['America/Martinique'],
  MR: ['Africa/Nouakchott'],
  MS: ['America/Montserrat'],
  MT: ['Europe/Malta'],
  MU: ['Indian/Mauritius'],
  MV: ['Indian/Maldives'],
  MW: ['Africa/Blantyre'],
  MX: ['America/Cancun', 'America/Matamoros', 'America/Mexico_City', 'America/Ciudad_Juarez', 'America/Mazatlan', 'America/Tijuana'],
  MY: ['Asia/Kuala_Lumpur'],
  MZ: ['Africa/Maputo'],
  NA: ['Africa/Windhoek'],
  NC: ['Pacific/Noumea'],
  NE: ['Africa/Niamey'],
  NF: ['Pacific/Norfolk'],
  NG: ['Africa/Lagos'],
  NI: ['America/Managua'],
  NL: ['Europe/Amsterdam'],
  NO: ['Europe/Oslo'],
  NP: ['Asia/Kathmandu'],
  NR: ['Pacific/Nauru'],
  NU: ['Pacific/Niue'],
  NZ: ['Pacific/Chatham', 'Pacific/Auckland'],
  OM: ['Asia/Muscat'],
  PA: ['America/Panama'],
  PE: ['America/Lima'],
  PF: ['Pacific/Gambier', 'Pacific/Marquesas', 'Pacific/Tahiti'],
  PG: ['Pacific/Bougainville', 'Pacific/Port_Moresby'],
  PH: ['Asia/Manila'],
  PK: ['Asia/Karachi'],
  PL: ['Europe/Warsaw'],
  PM: ['America/Miquelon'],
  PN: ['Pacific/Pitcairn'],
  PR: ['America/Puerto_Rico'],
  PT: ['Europe/Lisbon', 'Atlantic/Azores'],
  PW: ['Pacific/Palau'],
  PY: ['America/Asuncion'],
  QA: ['Asia/Qatar'],
  RE: ['Indian/Reunion'],
  RO: ['Europe/Bucharest'],
  RS: ['Europe/Belgrade'],
  RU: ['Asia/Kamchatka', 'Asia/Magadan', 'Asia/Vladivostok', 'Asia/Chita', 'Asia/Irkutsk', 'Asia/Novosibirsk', 'Asia/Omsk', 'Asia/Yekaterinburg', 'Europe/Astrakhan', 'Europe/Moscow', 'Europe/Kaliningrad'],
  RW: ['Africa/Kigali'],
  SA: ['Asia/Riyadh'],
  SB: ['Pacific/Guadalcanal'],
  SC: ['Indian/Mahe'],
  SD: ['Africa/Khartoum'],
  SE: ['Europe/Stockholm'],
  SG: ['Asia/Singapore'],
  SH: ['Atlantic/St_Helena'],
  SI: ['Europe/Ljubljana'],
  SJ: ['Arctic/Longyearbyen'],
  SK: ['Europe/Bratislava'],
  SL: ['Africa/Freetown'],
  SM: ['Europe/San_Marino'],
  SN: ['Africa/Dakar'],
  SO: ['Africa/Mogadishu'],
  SR: ['America/Paramaribo'],
  SS: ['Africa/Juba'],
  ST: ['Africa/Sao_Tome'],
  SV: ['America/El_Salvador'],
  SX: ['America/Lower_Princes'],
  SY: ['Asia/Damascus'],
  SZ: ['Africa/Mbabane'],
  TC: ['America/Grand_Turk'],
  TD: ['Africa/Ndjamena'],
  TF: ['Indian/Kerguelen'],
  TG: ['Africa/Lome'],
  TH: ['Asia/Bangkok'],
  TJ: ['Asia/Dushanbe'],
  TK: ['Pacific/Fakaofo'],
  TL: ['Asia/Dili'],
  TM: ['Asia/Ashgabat'],
  TN: ['Africa/Tunis'],
  TO: ['Pacific/Tongatapu'],
  TR: ['Europe/Istanbul'],
  TT: ['America/Port_of_Spain'],
  TV: ['Pacific/Funafuti'],
  TW: ['Asia/Taipei'],
  TZ: ['Africa/Dar_es_Salaam'],
  UA: ['Europe/Kyiv'],      // Simferopol is taken out: Kalmex assigns no disputed place to a country
  UG: ['Africa/Kampala'],
  UM: ['Pacific/Wake', 'Pacific/Midway'],
  US: ['America/New_York', 'America/Chicago', 'America/Denver', 'America/Phoenix', 'America/Los_Angeles', 'America/Anchorage', 'America/Adak', 'Pacific/Honolulu'],
  UY: ['America/Montevideo'],
  UZ: ['Asia/Samarkand'],
  VA: ['Europe/Vatican'],
  VC: ['America/St_Vincent'],
  VE: ['America/Caracas'],
  VG: ['America/Tortola'],
  VI: ['America/St_Thomas'],
  VN: ['Asia/Ho_Chi_Minh'],
  VU: ['Pacific/Efate'],
  WF: ['Pacific/Wallis'],
  WS: ['Pacific/Apia'],
  YE: ['Asia/Aden'],
  YT: ['Indian/Mayotte'],
  ZA: ['Africa/Johannesburg'],
  ZM: ['Africa/Lusaka'],
  ZW: ['Africa/Harare'],
})

/** A zone folded into the zone that keeps the same time: { 'America/Detroit': 'America/New_York' }. */
export const SAME_CLOCK = Object.freeze({
  'Antarctica/Vostok': 'Antarctica/Mawson',
  'Antarctica/Rothera': 'Antarctica/Palmer',
  'America/Argentina/Cordoba': 'America/Argentina/Buenos_Aires',
  'America/Argentina/Salta': 'America/Argentina/Buenos_Aires',
  'America/Argentina/Jujuy': 'America/Argentina/Buenos_Aires',
  'America/Argentina/Tucuman': 'America/Argentina/Buenos_Aires',
  'America/Argentina/Catamarca': 'America/Argentina/Buenos_Aires',
  'America/Argentina/La_Rioja': 'America/Argentina/Buenos_Aires',
  'America/Argentina/San_Juan': 'America/Argentina/Buenos_Aires',
  'America/Argentina/Mendoza': 'America/Argentina/Buenos_Aires',
  'America/Argentina/San_Luis': 'America/Argentina/Buenos_Aires',
  'America/Argentina/Rio_Gallegos': 'America/Argentina/Buenos_Aires',
  'America/Argentina/Ushuaia': 'America/Argentina/Buenos_Aires',
  'Australia/Melbourne': 'Australia/Sydney',
  'Australia/Hobart': 'Australia/Sydney',
  'Antarctica/Macquarie': 'Australia/Sydney',
  'Australia/Lindeman': 'Australia/Brisbane',
  'Australia/Broken_Hill': 'Australia/Adelaide',
  'America/Belem': 'America/Sao_Paulo',
  'America/Fortaleza': 'America/Sao_Paulo',
  'America/Recife': 'America/Sao_Paulo',
  'America/Araguaina': 'America/Sao_Paulo',
  'America/Maceio': 'America/Sao_Paulo',
  'America/Bahia': 'America/Sao_Paulo',
  'America/Santarem': 'America/Sao_Paulo',
  'America/Campo_Grande': 'America/Manaus',
  'America/Cuiaba': 'America/Manaus',
  'America/Porto_Velho': 'America/Manaus',
  'America/Boa_Vista': 'America/Manaus',
  'America/Rio_Branco': 'America/Eirunepe',
  'America/Iqaluit': 'America/Toronto',
  'America/Inuvik': 'America/Edmonton',
  'America/Glace_Bay': 'America/Halifax',
  'America/Moncton': 'America/Halifax',
  'America/Goose_Bay': 'America/Halifax',
  'America/Rankin_Inlet': 'America/Resolute',
  'America/Swift_Current': 'America/Regina',
  'America/Dawson_Creek': 'America/Creston',
  'America/Fort_Nelson': 'America/Creston',
  'America/Whitehorse': 'America/Creston',
  'America/Dawson': 'America/Creston',
  'America/Punta_Arenas': 'America/Coyhaique',
  'Asia/Famagusta': 'Asia/Nicosia',
  'Europe/Busingen': 'Europe/Berlin',
  'Africa/Ceuta': 'Europe/Madrid',
  'Pacific/Kosrae': 'Pacific/Pohnpei',
  'America/Scoresbysund': 'America/Nuuk',
  'Asia/Pontianak': 'Asia/Jakarta',
  'Asia/Qyzylorda': 'Asia/Almaty',
  'Asia/Qostanay': 'Asia/Almaty',
  'Asia/Aqtobe': 'Asia/Almaty',
  'Asia/Aqtau': 'Asia/Almaty',
  'Asia/Atyrau': 'Asia/Almaty',
  'Asia/Oral': 'Asia/Almaty',
  'Pacific/Kwajalein': 'Pacific/Majuro',
  'America/Merida': 'America/Mexico_City',
  'America/Monterrey': 'America/Mexico_City',
  'America/Chihuahua': 'America/Mexico_City',
  'America/Bahia_Banderas': 'America/Mexico_City',
  'America/Ojinaga': 'America/Matamoros',
  'America/Hermosillo': 'America/Mazatlan',
  'Asia/Kuching': 'Asia/Kuala_Lumpur',
  'Asia/Hebron': 'Asia/Gaza',
  'Atlantic/Madeira': 'Europe/Lisbon',
  'Europe/Kirov': 'Europe/Moscow',
  'Europe/Volgograd': 'Europe/Moscow',
  'Asia/Barnaul': 'Asia/Novosibirsk',
  'Asia/Tomsk': 'Asia/Novosibirsk',
  'Asia/Novokuznetsk': 'Asia/Novosibirsk',
  'Asia/Krasnoyarsk': 'Asia/Novosibirsk',
  'Asia/Ust-Nera': 'Asia/Vladivostok',
  'Europe/Saratov': 'Europe/Astrakhan',
  'Europe/Ulyanovsk': 'Europe/Astrakhan',
  'Europe/Samara': 'Europe/Astrakhan',
  'Asia/Yakutsk': 'Asia/Chita',
  'Asia/Khandyga': 'Asia/Chita',
  'Asia/Sakhalin': 'Asia/Magadan',
  'Asia/Srednekolymsk': 'Asia/Magadan',
  'Asia/Anadyr': 'Asia/Kamchatka',
  'America/Detroit': 'America/New_York',
  'America/Kentucky/Louisville': 'America/New_York',
  'America/Kentucky/Monticello': 'America/New_York',
  'America/Indiana/Indianapolis': 'America/New_York',
  'America/Indiana/Vincennes': 'America/New_York',
  'America/Indiana/Winamac': 'America/New_York',
  'America/Indiana/Marengo': 'America/New_York',
  'America/Indiana/Petersburg': 'America/New_York',
  'America/Indiana/Vevay': 'America/New_York',
  'America/Indiana/Tell_City': 'America/Chicago',
  'America/Indiana/Knox': 'America/Chicago',
  'America/Menominee': 'America/Chicago',
  'America/North_Dakota/Center': 'America/Chicago',
  'America/North_Dakota/New_Salem': 'America/Chicago',
  'America/North_Dakota/Beulah': 'America/Chicago',
  'America/Boise': 'America/Denver',
  'America/Juneau': 'America/Anchorage',
  'America/Sitka': 'America/Anchorage',
  'America/Metlakatla': 'America/Anchorage',
  'America/Yakutat': 'America/Anchorage',
  'America/Nome': 'America/Anchorage',
  'Asia/Tashkent': 'Asia/Samarkand',
})

const C = (locale, currency, zones) => ({ locale, currency, timeZone: zones[0], zones })

const COUNTRIES = Object.freeze({
  // Americas
  US: C('en-US', 'USD', ['America/New_York', 'America/Chicago', 'America/Denver', 'America/Phoenix', 'America/Los_Angeles', 'America/Anchorage', 'Pacific/Honolulu']),
  CA: C('en-CA', 'CAD', ['America/Toronto', 'America/Vancouver', 'America/Edmonton', 'America/Winnipeg', 'America/Halifax', 'America/St_Johns']),
  MX: C('es-MX', 'MXN', ['America/Mexico_City', 'America/Cancun', 'America/Tijuana']),
  BR: C('pt-BR', 'BRL', ['America/Sao_Paulo', 'America/Manaus']),
  AR: C('es-AR', 'ARS', ['America/Argentina/Buenos_Aires']),
  CL: C('es-CL', 'CLP', ['America/Santiago']),
  CO: C('es-CO', 'COP', ['America/Bogota']),
  PE: C('es-PE', 'PEN', ['America/Lima']),
  // Europe
  GB: C('en-GB', 'GBP', ['Europe/London']),
  IE: C('en-IE', 'EUR', ['Europe/Dublin']),
  FR: C('fr-FR', 'EUR', ['Europe/Paris']),
  DE: C('de-DE', 'EUR', ['Europe/Berlin']),
  AT: C('de-AT', 'EUR', ['Europe/Vienna']),
  CH: C('de-CH', 'CHF', ['Europe/Zurich']),
  NL: C('nl-NL', 'EUR', ['Europe/Amsterdam']),
  BE: C('nl-BE', 'EUR', ['Europe/Brussels']),
  LU: C('fr-LU', 'EUR', ['Europe/Luxembourg']),
  ES: C('es-ES', 'EUR', ['Europe/Madrid', 'Atlantic/Canary']),
  PT: C('pt-PT', 'EUR', ['Europe/Lisbon', 'Atlantic/Azores']),
  IT: C('it-IT', 'EUR', ['Europe/Rome']),
  GR: C('el-GR', 'EUR', ['Europe/Athens']),
  CY: C('el-CY', 'EUR', ['Asia/Nicosia']),
  MT: C('en-MT', 'EUR', ['Europe/Malta']),
  DK: C('da-DK', 'DKK', ['Europe/Copenhagen']),
  SE: C('sv-SE', 'SEK', ['Europe/Stockholm']),
  NO: C('nb-NO', 'NOK', ['Europe/Oslo']),
  FI: C('fi-FI', 'EUR', ['Europe/Helsinki']),
  IS: C('is-IS', 'ISK', ['Atlantic/Reykjavik']),
  PL: C('pl-PL', 'PLN', ['Europe/Warsaw']),
  CZ: C('cs-CZ', 'CZK', ['Europe/Prague']),
  SK: C('sk-SK', 'EUR', ['Europe/Bratislava']),
  HU: C('hu-HU', 'HUF', ['Europe/Budapest']),
  RO: C('ro-RO', 'RON', ['Europe/Bucharest']),
  BG: C('bg-BG', 'BGN', ['Europe/Sofia']),
  HR: C('hr-HR', 'EUR', ['Europe/Zagreb']),
  SI: C('sl-SI', 'EUR', ['Europe/Ljubljana']),
  RS: C('sr-RS', 'RSD', ['Europe/Belgrade']),
  EE: C('et-EE', 'EUR', ['Europe/Tallinn']),
  LV: C('lv-LV', 'EUR', ['Europe/Riga']),
  LT: C('lt-LT', 'EUR', ['Europe/Vilnius']),
  UA: C('uk-UA', 'UAH', ['Europe/Kyiv']),
  TR: C('tr-TR', 'TRY', ['Europe/Istanbul']),
  // Middle East and Africa
  IL: C('he-IL', 'ILS', ['Asia/Jerusalem']),
  AE: C('ar-AE', 'AED', ['Asia/Dubai']),
  SA: C('ar-SA', 'SAR', ['Asia/Riyadh']),
  QA: C('ar-QA', 'QAR', ['Asia/Qatar']),
  JO: C('ar-JO', 'JOD', ['Asia/Amman']),
  EG: C('ar-EG', 'EGP', ['Africa/Cairo']),
  MA: C('ar-MA', 'MAD', ['Africa/Casablanca']),
  ZA: C('en-ZA', 'ZAR', ['Africa/Johannesburg']),
  NG: C('en-NG', 'NGN', ['Africa/Lagos']),
  KE: C('en-KE', 'KES', ['Africa/Nairobi']),
  // Asia and Pacific
  IN: C('en-IN', 'INR', ['Asia/Kolkata']),
  PK: C('en-PK', 'PKR', ['Asia/Karachi']),
  BD: C('bn-BD', 'BDT', ['Asia/Dhaka']),
  LK: C('si-LK', 'LKR', ['Asia/Colombo']),
  CN: C('zh-CN', 'CNY', ['Asia/Shanghai']),
  HK: C('zh-HK', 'HKD', ['Asia/Hong_Kong']),
  TW: C('zh-TW', 'TWD', ['Asia/Taipei']),
  JP: C('ja-JP', 'JPY', ['Asia/Tokyo']),
  KR: C('ko-KR', 'KRW', ['Asia/Seoul']),
  SG: C('en-SG', 'SGD', ['Asia/Singapore']),
  MY: C('ms-MY', 'MYR', ['Asia/Kuala_Lumpur']),
  TH: C('th-TH', 'THB', ['Asia/Bangkok']),
  VN: C('vi-VN', 'VND', ['Asia/Ho_Chi_Minh']),
  PH: C('en-PH', 'PHP', ['Asia/Manila']),
  ID: C('id-ID', 'IDR', ['Asia/Jakarta', 'Asia/Makassar', 'Asia/Jayapura']),
  AU: C('en-AU', 'AUD', ['Australia/Sydney', 'Australia/Melbourne', 'Australia/Brisbane', 'Australia/Adelaide', 'Australia/Perth', 'Australia/Hobart', 'Australia/Darwin']),
  NZ: C('en-NZ', 'NZD', ['Pacific/Auckland']),
  RU: C('ru-RU', 'RUB', ['Europe/Moscow', 'Asia/Yekaterinburg', 'Asia/Novosibirsk', 'Asia/Vladivostok']),
  KZ: C('kk-KZ', 'KZT', ['Asia/Almaty']),
  GE: C('ka-GE', 'GEL', ['Asia/Tbilisi']),
  AM: C('hy-AM', 'AMD', ['Asia/Yerevan'])
})

/** The region settings per country: its locale, currency and main time zone. */
export const REGIONS = Object.freeze(Object.fromEntries(Object.entries(COUNTRIES).map(([k, v]) => [k, { locale: v.locale, currency: v.currency, timeZone: v.timeZone }])))
/** Every zone of a country, the main one first. */
export const ZONES = Object.freeze(Object.fromEntries(Object.entries(COUNTRIES).map(([k, v]) => [k, v.zones])))

export const COUNTRY_CODES = Object.freeze(Object.keys(REGIONS))
export const DEFAULT_COUNTRY = 'US'

// Generated from IANA tzdata 2026b Link records and zone.tab. For older browser spellings,
// ICU 78.2 identifies geographic zones that share another country's clock in the slim IANA data.
const IANA_LINKS = {
  "Africa/Asmera": "Africa/Asmara",
  "Africa/Timbuktu": "Africa/Abidjan",
  "America/Argentina/ComodRivadavia": "America/Argentina/Catamarca",
  "America/Atka": "America/Adak",
  "America/Buenos_Aires": "America/Argentina/Buenos_Aires",
  "America/Catamarca": "America/Argentina/Catamarca",
  "America/Coral_Harbour": "America/Atikokan",
  "America/Cordoba": "America/Argentina/Cordoba",
  "America/Ensenada": "America/Tijuana",
  "America/Fort_Wayne": "America/Indiana/Indianapolis",
  "America/Godthab": "America/Nuuk",
  "America/Indianapolis": "America/Indiana/Indianapolis",
  "America/Jujuy": "America/Argentina/Jujuy",
  "America/Knox_IN": "America/Indiana/Knox",
  "America/Louisville": "America/Kentucky/Louisville",
  "America/Mendoza": "America/Argentina/Mendoza",
  "America/Montreal": "America/Toronto",
  "America/Nipigon": "America/Toronto",
  "America/Pangnirtung": "America/Iqaluit",
  "America/Porto_Acre": "America/Rio_Branco",
  "America/Rainy_River": "America/Winnipeg",
  "America/Rosario": "America/Argentina/Cordoba",
  "America/Santa_Isabel": "America/Tijuana",
  "America/Shiprock": "America/Denver",
  "America/Thunder_Bay": "America/Toronto",
  "America/Virgin": "America/Puerto_Rico",
  "America/Yellowknife": "America/Edmonton",
  "Antarctica/South_Pole": "Pacific/Auckland",
  "Asia/Ashkhabad": "Asia/Ashgabat",
  "Asia/Calcutta": "Asia/Kolkata",
  "Asia/Choibalsan": "Asia/Ulaanbaatar",
  "Asia/Chongqing": "Asia/Shanghai",
  "Asia/Chungking": "Asia/Shanghai",
  "Asia/Dacca": "Asia/Dhaka",
  "Asia/Harbin": "Asia/Shanghai",
  "Asia/Istanbul": "Europe/Istanbul",
  "Asia/Kashgar": "Asia/Urumqi",
  "Asia/Katmandu": "Asia/Kathmandu",
  "Asia/Macao": "Asia/Macau",
  "Asia/Rangoon": "Asia/Yangon",
  "Asia/Saigon": "Asia/Ho_Chi_Minh",
  "Asia/Tel_Aviv": "Asia/Jerusalem",
  "Asia/Thimbu": "Asia/Thimphu",
  "Asia/Ujung_Pandang": "Asia/Makassar",
  "Asia/Ulan_Bator": "Asia/Ulaanbaatar",
  "Atlantic/Faeroe": "Atlantic/Faroe",
  "Atlantic/Jan_Mayen": "Europe/Berlin",
  "Australia/ACT": "Australia/Sydney",
  "Australia/Canberra": "Australia/Sydney",
  "Australia/Currie": "Australia/Hobart",
  "Australia/LHI": "Australia/Lord_Howe",
  "Australia/NSW": "Australia/Sydney",
  "Australia/North": "Australia/Darwin",
  "Australia/Queensland": "Australia/Brisbane",
  "Australia/South": "Australia/Adelaide",
  "Australia/Tasmania": "Australia/Hobart",
  "Australia/Victoria": "Australia/Melbourne",
  "Australia/West": "Australia/Perth",
  "Australia/Yancowinna": "Australia/Broken_Hill",
  "Brazil/Acre": "America/Rio_Branco",
  "Brazil/DeNoronha": "America/Noronha",
  "Brazil/East": "America/Sao_Paulo",
  "Brazil/West": "America/Manaus",
  "CET": "Europe/Brussels",
  "CST6CDT": "America/Chicago",
  "Canada/Atlantic": "America/Halifax",
  "Canada/Central": "America/Winnipeg",
  "Canada/Eastern": "America/Toronto",
  "Canada/Mountain": "America/Edmonton",
  "Canada/Newfoundland": "America/St_Johns",
  "Canada/Pacific": "America/Vancouver",
  "Canada/Saskatchewan": "America/Regina",
  "Canada/Yukon": "America/Whitehorse",
  "Chile/Continental": "America/Santiago",
  "Chile/EasterIsland": "Pacific/Easter",
  "Cuba": "America/Havana",
  "EET": "Europe/Athens",
  "EST": "America/Panama",
  "EST5EDT": "America/New_York",
  "Egypt": "Africa/Cairo",
  "Eire": "Europe/Dublin",
  "Etc/GMT+0": "Etc/GMT",
  "Etc/GMT-0": "Etc/GMT",
  "Etc/GMT0": "Etc/GMT",
  "Etc/Greenwich": "Etc/GMT",
  "Etc/UCT": "Etc/UTC",
  "Etc/Universal": "Etc/UTC",
  "Etc/Zulu": "Etc/UTC",
  "Europe/Belfast": "Europe/London",
  "Europe/Kiev": "Europe/Kyiv",
  "Europe/Nicosia": "Asia/Nicosia",
  "Europe/Tiraspol": "Europe/Chisinau",
  "Europe/Uzhgorod": "Europe/Kyiv",
  "Europe/Zaporozhye": "Europe/Kyiv",
  "GB": "Europe/London",
  "GB-Eire": "Europe/London",
  "GMT": "Etc/GMT",
  "GMT+0": "Etc/GMT",
  "GMT-0": "Etc/GMT",
  "GMT0": "Etc/GMT",
  "Greenwich": "Etc/GMT",
  "HST": "Pacific/Honolulu",
  "Hongkong": "Asia/Hong_Kong",
  "Iceland": "Africa/Abidjan",
  "Iran": "Asia/Tehran",
  "Israel": "Asia/Jerusalem",
  "Jamaica": "America/Jamaica",
  "Japan": "Asia/Tokyo",
  "Kwajalein": "Pacific/Kwajalein",
  "Libya": "Africa/Tripoli",
  "MET": "Europe/Brussels",
  "MST": "America/Phoenix",
  "MST7MDT": "America/Denver",
  "Mexico/BajaNorte": "America/Tijuana",
  "Mexico/BajaSur": "America/Mazatlan",
  "Mexico/General": "America/Mexico_City",
  "NZ": "Pacific/Auckland",
  "NZ-CHAT": "Pacific/Chatham",
  "Navajo": "America/Denver",
  "PRC": "Asia/Shanghai",
  "PST8PDT": "America/Los_Angeles",
  "Pacific/Enderbury": "Pacific/Kanton",
  "Pacific/Johnston": "Pacific/Honolulu",
  "Pacific/Ponape": "Pacific/Pohnpei",
  "Pacific/Samoa": "Pacific/Pago_Pago",
  "Pacific/Truk": "Pacific/Chuuk",
  "Pacific/Yap": "Pacific/Port_Moresby",
  "Poland": "Europe/Warsaw",
  "Portugal": "Europe/Lisbon",
  "ROC": "Asia/Taipei",
  "ROK": "Asia/Seoul",
  "Singapore": "Asia/Singapore",
  "Turkey": "Europe/Istanbul",
  "UCT": "Etc/UTC",
  "US/Alaska": "America/Anchorage",
  "US/Aleutian": "America/Adak",
  "US/Arizona": "America/Phoenix",
  "US/Central": "America/Chicago",
  "US/East-Indiana": "America/Indiana/Indianapolis",
  "US/Eastern": "America/New_York",
  "US/Hawaii": "Pacific/Honolulu",
  "US/Indiana-Starke": "America/Indiana/Knox",
  "US/Michigan": "America/Detroit",
  "US/Mountain": "America/Denver",
  "US/Pacific": "America/Los_Angeles",
  "US/Samoa": "Pacific/Pago_Pago",
  "UTC": "Etc/UTC",
  "Universal": "Etc/UTC",
  "W-SU": "Europe/Moscow",
  "WET": "Europe/Lisbon",
  "Zulu": "Etc/UTC"
}

// Time zone -> its country. Resolve backward links before looking up a country.
const ZONE_COUNTRY = {}
for (const [code, zones] of Object.entries(COUNTRY_ZONES)) for (const z of zones) if (!ZONE_COUNTRY[z]) ZONE_COUNTRY[z] = code
for (const [z, rep] of Object.entries(SAME_CLOCK)) if (!ZONE_COUNTRY[z] && ZONE_COUNTRY[rep]) ZONE_COUNTRY[z] = ZONE_COUNTRY[rep]
for (const [code, v] of Object.entries(COUNTRIES)) for (const z of v.zones) if (!ZONE_COUNTRY[z]) ZONE_COUNTRY[z] = code

function canonicalZone(zone) {
  return IANA_LINKS[zone] || zone
}

/** The region settings for a country code; unknown codes fall back to the default country. */
export function regionFor(country) {
  const code = String(country || '').toUpperCase()
  return { country: REGIONS[code] ? code : DEFAULT_COUNTRY, ...(REGIONS[code] || REGIONS[DEFAULT_COUNTRY]) }
}

/** The zones to choose from in a country: one for each different clock, east to west ([] when unknown). */
export function countryZones(country) { return COUNTRY_ZONES[String(country || '').toUpperCase()] || [] }

// The lists above run east to west, so their first zone can be a far island. The main zone of a country REGIONS knows
// stands there; these five are not in it and their list begins somewhere else than their capital.
const MAIN = { CD: 'Africa/Kinshasa', GL: 'America/Nuuk', KI: 'Pacific/Tarawa', PF: 'Pacific/Tahiti', PG: 'Pacific/Port_Moresby' }

/** The clock a country starts with when the person's own is not one of it; '' for a country without one. */
export function mainZone(country) {
  const code = String(country || '').toUpperCase()
  const zones = countryZones(code)
  const main = pickerZone(MAIN[code] || REGIONS[code]?.timeZone || '')
  return zones.includes(main) ? main : zones[0] || ''
}

/** The currency a country starts with when this table knows it, else ''. */
export function currencyOf(country) { const r = REGIONS[String(country || '').toUpperCase()]; return r ? r.currency : '' }

// A picker may fold equivalent clocks, but the saved zone must keep its own name and city.
export function pickerZone(zone) {
  const canonical = canonicalZone(zone)
  return SAME_CLOCK[canonical] || canonical
}

export function resolvePlace(country, zone) {
  return { country: country || '', zone: usableZone(zone) ? zone : mainZone(country) }
}

/** A zone in plain words: "New York (Eastern)" (city from the translation file, then the zone's own regional name
 *  in the person's language, Intl); the city alone when the regional name only repeats it. */
export function zoneLabel(zone, { lang = 'en', city = '', describe = true } = {}) {
  if (!describe && city) return city
  let generic = ''
  try {
    const part = new Intl.DateTimeFormat(lang, { timeZone: zone, timeZoneName: 'longGeneric' }).formatToParts(new Date()).find((p) => p.type === 'timeZoneName')
    generic = part ? part.value : ''
  } catch { /* old browser: the city only */ }
  generic = generic.replace(/\s*\([^)]*\)/g, '')   // no brackets inside the brackets
  if (/^en/i.test(lang)) generic = generic.replace(/ Time$/, '')
  if (/^he/i.test(lang) && city) generic = generic.replace(/^שעון /, '')   // the line already says "time"
  if (!city) return generic || zoneCity(zone)
  if (!generic || generic === city || generic.includes(city) || city.includes(generic)) return city
  return `${city} (${generic})`
}

/** True when two zones show the same time all year (now and in the other season): a device in Berlin and a business in Paris. */
export function sameClock(a, b) {
  if (!a || !b) return false
  if (a === b) return true
  try {
    const at = (zone, d) => new Intl.DateTimeFormat('en-US', { timeZone: zone, timeZoneName: 'longOffset' }).formatToParts(d).find((p) => p.type === 'timeZoneName').value
    const now = Date.now()
    return [0, 91, 182, 273].every((days) => { const d = new Date(now + days * 86400000); return at(a, d) === at(b, d) })
  } catch { return false }
}

/** Suggest a place only when the browser resolves an actual zone. */
export function detectPlace({ timeZone } = browserHints()) {
  if (!usableZone(timeZone)) return { country: '', zone: '' }
  const canonical = canonicalZone(timeZone)
  if (/^((Etc\/)?(GMT|UTC))$/.test(canonical)) return { country: '', zone: '' }
  return { country: ZONE_COUNTRY[canonical] || '', zone: usableZone(canonical) ? canonical : timeZone }
}

/** The city of a time zone, from its name ("America/New_York" -> "New York"), for languages without a word for it. */
export function zoneCity(zone) {
  return String(zone || '').split('/').pop().replace(/_/g, ' ')
}

/** Best guess of the person's country from the browser: time zone first, then the language region. */
export function guessCountry({ timeZone, languages = [] } = {}) {
  const detected = detectPlace({ timeZone }).country
  if (detected) return detected
  for (const tag of languages) {
    const region = String(tag || '').split(/[-_]/)[1]
    if (region && REGIONS[region.toUpperCase()]) return region.toUpperCase()
  }
  return DEFAULT_COUNTRY
}

/** The browser's own zone when the table knows it, else the main zone of the guessed country. */
export function guessZone(hints = {}) {
  const country = guessCountry(hints)
  const { zone } = resolvePlace(country, detectPlace(hints).zone)
  return countryZones(country).includes(zone) ? zone : (mainZone(country) || (REGIONS[country] ? REGIONS[country].timeZone : zone))
}

/** The browser's own hints, for guessCountry and guessZone. */
export function browserHints(win = globalThis) {
  const timeZone = browserZone()      // '' when the browser cannot tell its zone ("Etc/Unknown")
  const nav = win.navigator || {}
  return { timeZone, languages: nav.languages && nav.languages.length ? [...nav.languages] : [nav.language].filter(Boolean) }
}
