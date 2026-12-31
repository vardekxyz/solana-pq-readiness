// Exercises @qavvi/capsules offline readiness reader (decode + signature verification only; no re-encoding).
import { inspectReadiness } from "@qavvi/capsules/readiness";

import { check } from "../read.mjs";

await check("qavvi/qavvi-agent-kit", "@qavvi/capsules", "0.37.0", {
  read: (bytes) => {
    const result = inspectReadiness(new Uint8Array(bytes));
    if (!result.signaturesVerified) {
      throw new Error("Signature verification failed");
    }
    return result;
  },
  write: () => {
    throw new Error(
      "inspectReadiness is read-only and does not re-encode transactions",
    );
  },
  isV2: (result) => result.format === "v2",
});
