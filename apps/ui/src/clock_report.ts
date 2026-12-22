import { reportBrowserClock } from "./api/system";
import { runsChanged } from "./live_store";

/** The browser's IANA time zone, or null when the runtime does not expose one. */
function browserTimeZone(): string | null {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || null;
  } catch {
    return null;
  }
}

/**
 * Reports the browser clock and time zone now. The Pi has no RTC, so the
 * server steps its clock when it is unsynchronised, and reports show run
 * times in the user's zone instead of the image default. When the report
 * re-dated runs recorded on the unset clock, History reloads. A failed report
 * is logged, never thrown.
 */
export async function reportClock(): Promise<void> {
  try {
    const result = await reportBrowserClock(Date.now(), browserTimeZone());
    if (result.runs_corrected > 0) {
      runsChanged.value += 1;
    }
  } catch (error: unknown) {
    console.warn("Browser clock report failed", error);
  }
}
