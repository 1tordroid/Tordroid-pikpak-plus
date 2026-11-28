/**
 * The text to show for a failed API call.
 *
 * Most API errors carry a short label in `error` and the readable sentence
 * in `message` (for example 401, 403 and validation errors); some only have
 * `error`. Two statuses differ:
 * - 507 (PikPak storage full): `error` is the advice for the user and
 *   `message` is PikPak's raw reply.
 * - 429 (PikPak sign-in cooldown): `retry_after` says when to try again.
 *
 * No imports on purpose, so tests can load this file directly.
 */
export interface ApiErrorBody {
  error?: unknown;
  message?: unknown;
  retry_after?: unknown;
}

const text = (value: unknown): string =>
  typeof value === "string" ? value.trim() : "";

export function retryAfterSeconds(body: ApiErrorBody | undefined): number {
  const seconds = Number(body?.retry_after);
  return Number.isFinite(seconds) && seconds > 0 ? Math.ceil(seconds) : 30;
}

export function apiErrorText(
  status: number | undefined,
  body: ApiErrorBody | undefined,
  fallback: string,
): string {
  const error = text(body?.error);
  const message = text(body?.message);

  if (status === 507) return error || message || fallback;
  if (status === 429) {
    return `PikPak is busy right now. Please try again in ${retryAfterSeconds(body)} seconds.`;
  }
  return message || error || fallback;
}
