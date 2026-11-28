/**
 * Client Unit Test Suite: API error texts and the add-link result box
 *
 * Verifies:
 * 1. apiErrorText prefers the readable `message`, falls back to `error`.
 * 2. 507 (PikPak storage full) shows the server's advice, not PikPak's raw reply.
 * 3. 429 (PikPak sign-in cooldown) says when to try again, using retry_after.
 * 4. The add-link card colours its result from an explicit error flag, so
 *    failures such as "PikPak storage is full" or "Account blocked" are red.
 */

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const CLIENT_DIR = path.resolve(__dirname, "..");

console.log("=== STARTING API ERROR TEXT TEST SUITE ===");

let passedTests = 0;
let failedTests = 0;

async function runTest(
  name: string,
  fn: () => void | Promise<void>,
): Promise<void> {
  try {
    await fn();
    console.log(`  ✓ PASS: ${name}`);
    passedTests++;
  } catch (err: unknown) {
    console.error(`  ✗ FAIL: ${name}`);
    console.error(err);
    failedTests++;
  }
}

async function runAll() {
  // Loaded by URL so the TypeScript project does not need .ts import paths
  const modulePath = path.join(CLIENT_DIR, "src", "lib", "api-error-text.ts");
  const { apiErrorText, retryAfterSeconds } = await import(
    pathToFileURL(modulePath).href
  );

  await runTest("Prefers message, falls back to error, then fallback", () => {
    assert.equal(
      apiErrorText(
        403,
        {
          error: "Account blocked",
          message: "Your account has been blocked. You cannot perform this action.",
        },
        "x",
      ),
      "Your account has been blocked. You cannot perform this action.",
    );
    assert.equal(
      apiErrorText(400, { error: "File size exceeds the 25 GB limit" }, "x"),
      "File size exceeds the 25 GB limit",
    );
    assert.equal(apiErrorText(500, {}, "Failed to add magnet link"), "Failed to add magnet link");
    assert.equal(apiErrorText(500, undefined, "fallback"), "fallback");
  });

  await runTest("507 shows the storage-full advice", () => {
    assert.equal(
      apiErrorText(
        507,
        {
          error:
            "PikPak storage is full. Please delete older files or wait for scheduled cleanup.",
          message: "Storage space is not enough",
          code: "STORAGE_FULL",
        } as Record<string, unknown>,
        "x",
      ),
      "PikPak storage is full. Please delete older files or wait for scheduled cleanup.",
    );
  });

  await runTest("429 says when to try again", () => {
    assert.equal(retryAfterSeconds({ retry_after: 30 }), 30);
    assert.equal(retryAfterSeconds({ retry_after: "12.2" }), 13);
    assert.equal(retryAfterSeconds({}), 30);
    assert.match(
      apiErrorText(429, { error: "Rate limit cooldown active", retry_after: 45 }, "x"),
      /try again in 45 seconds/,
    );
  });

  await runTest("Add-link card uses an explicit error flag", () => {
    const card = fs.readFileSync(
      path.join(
        CLIENT_DIR,
        "src",
        "components",
        "features",
        "create-share",
        "magnet-input-card.tsx",
      ),
      "utf-8",
    );
    assert.match(card, /setIsError\(true\)/, "catch must set the error flag");
    assert.doesNotMatch(
      card,
      /message\.includes\(/,
      "the result colour must not depend on words in the message",
    );
  });

  console.log("\n=== TEST EXECUTION SUMMARY ===");
  console.log(`Total tests run: ${passedTests + failedTests}`);
  console.log(`Passed: ${passedTests}`);
  console.log(`Failed: ${failedTests}`);
  if (failedTests > 0) process.exit(1);
}

runAll().catch((err) => {
  console.error("Test runner encountered unexpected error:", err);
  process.exit(1);
});
