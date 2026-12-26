import en from "@/messages/en.json";
import hi from "@/messages/hi.json";

export type SupportedLocale = "en" | "hi";

export type MessageCatalog = typeof en;

export interface LanguageOption {
  code: string;
  label: string;
}

// Matches backend ALLOWED_LANGUAGES (English + 22 Scheduled Indian Languages).
export const ALLOWED_LANGUAGE_OPTIONS: readonly LanguageOption[] = [
  { code: "en", label: "English" },
  { code: "hi", label: "Hindi (हिन्दी)" },
  { code: "as", label: "Assamese (অসমীয়া)" },
  { code: "bn", label: "Bengali (বাংলা)" },
  { code: "brx", label: "Bodo (बड़ो)" },
  { code: "doi", label: "Dogri (डोगरी)" },
  { code: "gu", label: "Gujarati (ગુજરાતી)" },
  { code: "kn", label: "Kannada (ಕನ್ನಡ)" },
  { code: "ks", label: "Kashmiri (कॉशुर)" },
  { code: "kok", label: "Konkani (कोंकणी)" },
  { code: "mai", label: "Maithili (मैथिली)" },
  { code: "ml", label: "Malayalam (മലയാളം)" },
  { code: "mni", label: "Manipuri (মৈতৈলোন্)" },
  { code: "mr", label: "Marathi (मराठी)" },
  { code: "ne", label: "Nepali (नेपाली)" },
  { code: "or", label: "Odia (ଓଡ଼ିଆ)" },
  { code: "pa", label: "Punjabi (ਪੰਜਾਬੀ)" },
  { code: "sa", label: "Sanskrit (संस्कृतम्)" },
  { code: "sat", label: "Santali (ᱥᱟᱱᱛᱟᱲᱤ)" },
  { code: "sd", label: "Sindhi (सिंधी)" },
  { code: "ta", label: "Tamil (தமிழ்)" },
  { code: "te", label: "Telugu (తెలుగు)" },
  { code: "ur", label: "Urdu (اردو)" },
] as const;

const CATALOGS: Record<SupportedLocale, MessageCatalog> = {
  en,
  hi,
};

export function getMessages(locale: SupportedLocale = "en"): MessageCatalog {
  return CATALOGS[locale] ?? CATALOGS.en;
}

export function resolveMessages(languageCode: string | null | undefined): {
  locale: SupportedLocale;
  catalog: MessageCatalog;
  isFallbackCatalog: boolean;
} {
  const normalized = (languageCode ?? "en").trim().toLowerCase();
  if (normalized === "hi") {
    return { locale: "hi", catalog: hi, isFallbackCatalog: false };
  }
  if (normalized === "en") {
    return { locale: "en", catalog: en, isFallbackCatalog: false };
  }
  return { locale: "en", catalog: en, isFallbackCatalog: true };
}
