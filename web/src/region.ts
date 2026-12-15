import { getLocale } from "./i18n";
import type { Capability, CloudAccount, ProviderPreset } from "./types";

export function isMainland(account?: Pick<CloudAccount, "channel" | "region" | "signed_in"> | null): boolean {
  return account?.region === "cn" || getLocale() === "zh-CN";
}

export function looksLikeForeignNumber(value: string): boolean {
  return /^\s*(\+|00)(?!86)\d/.test(value);
}

export interface OwnKeyWay {
  id: "quantid";
  preset: "custom";
  label: string;
  keyUrl: string;
  baseUrl: string;
  chatModel: string;
  guiModel: string;
  covers: Capability[];
}

const QUANTID: OwnKeyWay = {
  id: "quantid",
  preset: "custom",
  label: "Quantrinity /v1",
  keyUrl: "https://id.quantmail.in",
  baseUrl: "https://ai.quantrinity.in/v1",
  chatModel: "",
  guiModel: "",
  covers: ["chat", "vision", "image", "video"],
};

export function ownKeyWay(_account?: Pick<CloudAccount, "channel" | "region" | "signed_in"> | null): OwnKeyWay {
  return QUANTID;
}

export function ownKeyLine(t: (s: string) => string, _account?: Pick<CloudAccount, "channel" | "region" | "signed_in"> | null): string {
  return t("QuantID signs you in at id.quantmail.in; model calls route through https://ai.quantrinity.in/v1, with no provider key to manage.");
}

export function modelSees(id: string): boolean | null {
  const name = (id || "").toLowerCase().split("/").pop() ?? "";
  if (!name) return null;
  if (name.startsWith("deepseek")) return /v4\.1|vision|ocr/.test(name);
  if (name.startsWith("qwen")) return name.includes("-vl") || name.startsWith("qwen3.8") ? true : null;
  return null;
}

export function orderPresets(ids: string[], _presets: Record<string, ProviderPreset>, _account?: Pick<CloudAccount, "channel" | "region" | "signed_in"> | null): string[] {
  return ids;
}
