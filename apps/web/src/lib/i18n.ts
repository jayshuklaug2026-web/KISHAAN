import en from "@/messages/en.json";
import hi from "@/messages/hi.json";

export type SupportedLocale = "en" | "hi";

export type MessageCatalog = typeof en;

const CATALOGS: Record<SupportedLocale, MessageCatalog> = {
  en,
  hi,
};

export function getMessages(locale: SupportedLocale = "en"): MessageCatalog {
  return CATALOGS[locale] ?? CATALOGS.en;
}
