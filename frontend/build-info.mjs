import { execFileSync } from "node:child_process";

function git(args) {
  try {
    return execFileSync("git", args, {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
    }).trim();
  } catch {
    return "";
  }
}

function first(...values) {
  return values.find((value) => value?.trim())?.trim() ?? "";
}

// v0.YYYYMMDD.HHMM.<sha>: the commit's minute on the Chicago clock, 24-hour,
// as in the other Dr.XAS apps; empty for a date that does not parse.
export function chicagoMinute(date) {
  const when = new Date(date);
  if (Number.isNaN(when.getTime())) return "";
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Chicago", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(when).map((part) => [part.type, part.value]));
  return `${parts.year}${parts.month}${parts.day}.${parts.hour}${parts.minute}`;
}

// Resolved once at build time; only public build metadata reaches the bundle.
export function resolveBuildInfo(env = process.env) {
  const date = first(env.APP_BUILD_DATE, git(["log", "-1", "--format=%cI"]), new Date().toISOString());
  const fullSha = first(
    env.APP_BUILD_SHA,
    env.RENDER_GIT_COMMIT,
    env.VERCEL_GIT_COMMIT_SHA,
    env.GITHUB_SHA,
    env.COMMIT_SHA,
    env.SOURCE_VERSION,
    git(["rev-parse", "HEAD"]),
  );
  const sha = fullSha.slice(0, 5);
  const suffix = [chicagoMinute(date), sha].filter(Boolean).join(".");
  return { date, fullSha, label: suffix ? `v0.${suffix}` : "" };
}
