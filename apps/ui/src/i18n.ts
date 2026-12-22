import { signal } from "@preact/signals";

import en from "./i18n/catalogs/en.json" with { type: "json" };

type Catalog = Record<string, string>;
export type Lang = "en" | "nl";

export type NumberVar = {
  number: number;
  options?: Intl.NumberFormatOptions;
};

const PLACEHOLDER_RE = /\{([a-zA-Z0-9_]+)\}/g;
const catalogs: Record<Lang, Catalog | null> = { en, nl: null };

/** The active UI language; reading it inside a render or computed subscribes. */
export const lang = signal<Lang>("en");

export function normalizeLang(value: string | null | undefined): Lang {
  return String(value ?? "")
    .trim()
    .toLowerCase()
    .startsWith("nl")
    ? "nl"
    : "en";
}

/** Bumped by every `setLanguage`: only the latest pick applies. */
let languageRequest = 0;

/**
 * Loads the catalog (Dutch is a separate lazy chunk), then switches language.
 * A pick made while the Dutch chunk loads wins over it.
 */
export async function setLanguage(value: string): Promise<void> {
  const next = normalizeLang(value);
  const request = ++languageRequest;
  if (catalogs[next] === null) {
    catalogs[next] = (await import("./i18n/catalogs/nl.json")).default;
  }
  if (request !== languageRequest) {
    return;
  }
  lang.value = next;
  globalThis.document?.documentElement.setAttribute("lang", next);
}

const numberFormats = new Map<string, Intl.NumberFormat>();

/** The number format of a language and options, made once. */
export function numberFormat(
  language: Lang,
  options?: Intl.NumberFormatOptions,
): Intl.NumberFormat {
  const key = language + JSON.stringify(options);
  let format = numberFormats.get(key);
  if (!format) {
    format = new Intl.NumberFormat(language, options);
    numberFormats.set(key, format);
  }
  return format;
}

function formatVar(language: Lang, value: unknown): string {
  if (typeof value === "object" && value !== null && "number" in value) {
    const { number, options } = value as NumberVar;
    return Number.isFinite(number)
      ? numberFormat(language, options).format(number)
      : "--";
  }
  if (typeof value === "number") {
    return Number.isFinite(value) ? numberFormat(language).format(value) : "--";
  }
  return String(value);
}

function lookup(language: Lang, key: string): string | undefined {
  return catalogs[language]?.[key] || en[key as keyof typeof en];
}

/**
 * Translates `key` in `language`, falling back to English, then the key.
 *
 * A `count` of exactly 1 reads the key's singular `<key>_one` when the catalog
 * has one, so a counted text never hedges "sensor(s)".
 */
export function translate(
  language: Lang,
  key: string,
  vars?: Record<string, unknown>,
): string {
  const singular = vars?.["count"] === 1 ? lookup(language, `${key}_one`) : "";
  const template = singular || lookup(language, key) || key;
  if (!vars) {
    return template;
  }
  return template.replace(PLACEHOLDER_RE, (match, name: string) =>
    Object.hasOwn(vars, name) ? formatVar(language, vars[name]) : match,
  );
}

/** Translates `key` in the active language. */
export function t(key: string, vars?: Record<string, unknown>): string {
  return translate(lang.value, key, vars);
}
