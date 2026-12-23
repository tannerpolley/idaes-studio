import type { NoticeAction } from "../state/studioStore";
import { formatUnitName, message } from "./engineeringFormat";

export interface ParsedError {
  text: string;
  code?: string;
  action?: NoticeAction;
}

export interface ParseErrorContext {
  removedUnits?: readonly string[];
}

const BANNED_FALLBACK = [
  [/\bMCP\b/g, "AI Assistant"],
  [/\bJSON\b/g, "data"],
  [/\bAPI\b/g, "service"],
  [/\bschema\b/gi, "format"],
  [/\bendpoint\b/gi, "route"],
  [/\bpatch\b/gi, "edit"],
  [/\bop\b/g, "action"],
] as const;

function cleanText(raw: string): string {
  let out = raw
    .replace(/^\s*\d{3}\s+/, "")
    .replace(/^Value error,\s*/i, "")
    .replace(/[{}]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  out = message(out);
  for (const [pattern, replacement] of BANNED_FALLBACK) {
    out = out.replace(pattern, replacement);
  }
  return out.replace(/\s+/g, " ").trim() || "An unexpected error occurred";
}

function extractPayload(error: unknown): {
  status?: number;
  code?: string;
  rawMessage: string;
} {
  let code: string | undefined;
  let raw = "";
  if (error instanceof Error) {
    raw = error.message;
  } else if (error && typeof error === "object") {
    const obj = error as Record<string, unknown>;
    if (typeof obj.code === "string") code = obj.code;
    if (typeof obj.message === "string") raw = obj.message;
    else raw = String(error);
  } else {
    raw = String(error ?? "");
  }

  let status: number | undefined;
  let body = raw.trim().replace(/^Error:\s*/i, "");
  const statusMatch = body.match(/^(\d{3})\s+([\s\S]*)$/);
  if (statusMatch) {
    status = Number(statusMatch[1]);
    body = statusMatch[2].trim();
  }

  let rawMessage = body;
  if (body.startsWith("{") || body.startsWith("[")) {
    try {
      const parsed = JSON.parse(body) as Record<string, unknown>;
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        const err = parsed.error;
        if (err && typeof err === "object" && !Array.isArray(err)) {
          const e = err as Record<string, unknown>;
          if (typeof e.code === "string") code = e.code;
          if (typeof e.message === "string") rawMessage = e.message;
        } else if (typeof parsed.detail === "string") {
          rawMessage = parsed.detail;
        } else if (Array.isArray(parsed.detail)) {
          const msgs = parsed.detail
            .map((item) => {
              const s =
                item && typeof item === "object" && "msg" in item
                  ? String((item as Record<string, unknown>).msg)
                  : String(item);
              return s.replace(/^Value error,\s*/i, "").trim();
            })
            .filter(Boolean);
          if (msgs.length) rawMessage = msgs.join("; ");
        } else if (
          parsed.detail &&
          typeof parsed.detail === "object" &&
          !Array.isArray(parsed.detail)
        ) {
          const d = parsed.detail as Record<string, unknown>;
          if (typeof d.code === "string") code = d.code;
          if (typeof d.message === "string") rawMessage = d.message;
        } else if (typeof parsed.message === "string") {
          rawMessage = parsed.message;
        }
      }
    } catch {
      // Not valid JSON; keep body as-is for cleaning.
    }
  }

  return { status, code, rawMessage };
}

export function parseError(
  error: unknown,
  context?: ParseErrorContext,
): ParsedError {
  const { status, code, rawMessage } = extractPayload(error);

  if (
    code === "JOB_RUNNING" ||
    (status === 409 && /job is running|busy/i.test(rawMessage))
  ) {
    return {
      text: "A solver run is already in progress",
      code: code ?? "JOB_RUNNING",
    };
  }

  if (
    code === "REV_CONFLICT" ||
    status === 409 ||
    /expected rev\b|revision conflict/i.test(rawMessage)
  ) {
    return {
      text: "Model changed; refreshed",
      code: code ?? "REV_CONFLICT",
      action: "reload",
    };
  }

  const dofMatch = rawMessage.match(/Model has (-?\d+) degrees? of freedom/i);
  if (dofMatch) {
    const dof = Number(dofMatch[1]);
    const text =
      dof > 0
        ? dof === 1
          ? "1 specification is missing"
          : `${dof} specifications are missing`
        : dof < 0
          ? Math.abs(dof) === 1
            ? "1 extra specification must be released"
            : `${Math.abs(dof)} extra specifications must be released`
          : "Model is already square";
    return { text, code, action: "diagnostics" };
  }

  const removedUnits =
    context?.removedUnits ??
    (error &&
    typeof error === "object" &&
    Array.isArray((error as { removedUnits?: unknown }).removedUnits)
      ? (error as { removedUnits: unknown[] }).removedUnits.filter(
          (u): u is string => typeof u === "string",
        )
      : undefined);

  const attrMatch = rawMessage.match(/has no attribute ['"]([A-Za-z0-9_]+)['"]/);
  if (attrMatch && removedUnits?.includes(attrMatch[1])) {
    const unitName = formatUnitName(attrMatch[1]);
    return {
      text: `${unitName} is used by this project's own model code, so it can't be removed here`,
      code,
      action: "files",
    };
  }

  const text = cleanText(rawMessage);
  let action: NoticeAction | undefined;
  if (
    code === "SOLVE_FAILED" ||
    /infeasible|did not converge|restoration failed|max iterations/i.test(
      rawMessage,
    )
  ) {
    action = "diagnostics";
  } else if (/property[_\s]package|reaction[_\s]package/i.test(rawMessage)) {
    action = "thermodynamics";
  }

  return {
    text,
    ...(code ? { code } : {}),
    ...(action ? { action } : {}),
  };
}
