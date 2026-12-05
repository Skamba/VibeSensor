import { expect, test } from "vitest";

import { NetworkError } from "../src/api/http";
import { errorMessage } from "../src/app_store";
import {
  downloadFile,
  filenameFromDisposition,
} from "../src/pages/history/download";
import { t } from "../src/i18n";
import { route, stubFetch } from "./fetch_stub";

const fetchStub = stubFetch();

test("filenameFromDisposition decodes UTF-8 and falls back when needed", () => {
  expect(
    filenameFromDisposition(
      "attachment; filename*=UTF-8''run%20%C3%BC.pdf",
      "fallback.pdf",
    ),
  ).toBe("run ü.pdf");
  expect(
    filenameFromDisposition(
      'attachment; filename="run-001_report.pdf"',
      "fallback.pdf",
    ),
  ).toBe("run-001_report.pdf");
  expect(filenameFromDisposition(null, "fallback.pdf")).toBe("fallback.pdf");
  expect(filenameFromDisposition("attachment", "fallback.pdf")).toBe(
    "fallback.pdf",
  );
});

test("a download the phone cannot reach reads as catalog text, not the browser's", async () => {
  fetchStub.use(
    route("GET /api/history/r1/report.pdf", () => {
      throw new TypeError("Failed to fetch");
    }),
  );
  const failure = await downloadFile(
    "/api/history/r1/report.pdf",
    "r1.pdf",
  ).catch((error: unknown) => error);
  expect(failure).toBeInstanceOf(NetworkError);
  expect(errorMessage(failure, "fallback")).toBe(t("status.network_error"));
});
