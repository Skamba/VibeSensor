import { expect, test } from "vitest";

import { emptyLogText } from "../src/components/maintenance";

test.each([
  ["idle", "No updater log yet"],
  ["success", "No updater log yet"],
  ["running", "Waiting for updater log"],
  ["failed", "No failure log was captured"],
])("an empty log of a job in state %s says why", (state, title) => {
  expect(emptyLogText("update", state).title).toBe(title);
});

test("a cancelled flash without a log reads as a failed one", () => {
  expect(emptyLogText("esp_flash", "cancelled")).toEqual(
    emptyLogText("esp_flash", "failed"),
  );
});
