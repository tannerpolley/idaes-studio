import { qualified } from "../../utils/engineeringFormat";

export const BANNED_PATTERN =
  /\bMCP\b|\bJSON\b|\bAPI\b|\bschema\b|\bendpoint\b|\bpatch\b|\bop\b|fs\.|m\.dual|properties\[0|T_FEED|TOL_BOT|\ba0\d\b|idaes\.models|StoichiometricReactor|GenericParameterBlock|_unit\b/;

const UNREADABLE_PATTERN =
  /\$databank|\btype_id\b|\bconfig\b|\ba[0-4]\b|Traceback|(?:Type|Value|Key|Attribute|Runtime|Syntax|Internal)Error|Exception:|Failed to fetch|NetworkError|^\s*[<[{]|[\r\n]/;

const GENERIC_STATUS_TEXT =
  /^(?:Edit rejected|Internal Server Error|Bad Gateway|Service Unavailable|Gateway Timeout|Bad Request|Unprocessable Entity|Forbidden|Unauthorized|Not Found)$/i;

function unwrapErrorText(raw: string): string {
  const withoutStatus = raw.replace(/^\d{3}\s+/, "").trim();
  if (!withoutStatus.startsWith("{")) return withoutStatus;
  try {
    const parsed = JSON.parse(withoutStatus) as {
      detail?: unknown;
      message?: unknown;
      error?: { message?: unknown };
      errors?: { message?: unknown }[];
    };
    if (typeof parsed.detail === "string") return parsed.detail.trim();
    if (typeof parsed.errors?.[0]?.message === "string")
      return parsed.errors[0].message.trim();
    if (typeof parsed.error?.message === "string")
      return parsed.error.message.trim();
    if (typeof parsed.message === "string") return parsed.message.trim();
  } catch {
    // Keep raw text so readability check below rejects raw JSON.
  }
  return withoutStatus;
}

export function readableErrorMessage(err: unknown, fallback: string): string {
  const raw = (err instanceof Error ? err.message : String(err)).trim();
  const text = unwrapErrorText(raw);
  if (
    !text ||
    text.length > 240 ||
    !/[A-Za-z]/.test(text) ||
    GENERIC_STATUS_TEXT.test(text) ||
    BANNED_PATTERN.test(text) ||
    UNREADABLE_PATTERN.test(text)
  ) {
    return fallback;
  }
  return text;
}

export function sanitizeServerMessage(text: string): string {
  const clean = text.trim();
  if (!clean) return "";
  if (BANNED_PATTERN.test(clean)) {
    return clean.replace(/\bfs\.[\w.]+(?:\[[^\]]*\])?/g, qualified);
  }
  return clean;
}
