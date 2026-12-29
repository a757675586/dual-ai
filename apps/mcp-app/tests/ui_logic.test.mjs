import test from "node:test";
import assert from "node:assert/strict";

import {
  SETTINGS_TABS,
  buildCommandPaletteItems,
  classifyAccountErrorLabels,
  classifyDesktopUpgradeGuard,
  deriveMostConstrainedQuota,
  filterCommandPaletteItems,
  resolveSettingsTabForTarget,
} from "../src/state_helpers.js";

test("resolveSettingsTabForTarget maps deep-links to the exact 3 Settings tabs", () => {
  assert.deepEqual(SETTINGS_TABS, ["connect", "insights", "system"]);
  assert.equal(resolveSettingsTabForTarget({ scrollToGateway: true }), "connect");
  assert.equal(resolveSettingsTabForTarget({ scrollToProviders: true }), "connect");
  assert.equal(resolveSettingsTabForTarget({ scrollToUsage: true }), "insights");
  assert.equal(resolveSettingsTabForTarget({ scrollToMemory: true }), "insights");
  assert.equal(resolveSettingsTabForTarget({ scrollToIdentity: true }), "system");
  assert.equal(resolveSettingsTabForTarget({ scrollToUpdate: true }), "system");
  assert.equal(resolveSettingsTabForTarget({ tab: "insights" }), "insights");
  assert.equal(resolveSettingsTabForTarget({ tab: "invalid_tab" }), "");
});

test("deriveMostConstrainedQuota picks the tightest quota window and severity", () => {
  assert.equal(deriveMostConstrainedQuota(null), null);
  assert.equal(deriveMostConstrainedQuota({ codex: {} }), null);

  const healthy = deriveMostConstrainedQuota({
    gemini: { weekly: 42.3, "5h": 97.0 },
    claude: { weekly: 98.0, "5h": 99.5 },
  });
  assert.equal(healthy.family, "gemini");
  assert.equal(healthy.window, "weekly");
  assert.equal(healthy.pct, 42);
  assert.equal(healthy.level, "ok");

  const tight = deriveMostConstrainedQuota({
    gemini: { weekly: 38.0, "5h": 18.4 },
    claude: { weekly: 85.0, "5h": 90.0 },
  });
  assert.equal(tight.family, "gemini");
  assert.equal(tight.window, "5h");
  assert.equal(tight.pct, 18);
  assert.equal(tight.level, "warn");

  const critical = deriveMostConstrainedQuota({
    gemini: { weekly: 38.0, "5h": 18.4 },
    claude: { weekly: 9.2, "5h": 50.0 },
  });
  assert.equal(critical.family, "claude");
  assert.equal(critical.pct, 9);
  assert.equal(critical.level, "critical");
});

test("Ctrl+K Command Palette prioritizes running sessions, freezes order, and filters cleanly", () => {
  const frozen = buildCommandPaletteItems(
    {
      activeRuns: [
        { run_id: "r_old", status: "done", dialog_title: "Old finished task", model: "gpt-6.3", updated_at: 200 },
        { run_id: "r_live", status: "running", dialog_title: "Live debug task", model: "claude-opus", updated_at: 100 },
      ],
      profiles: [
        { id: "default", name: "个人" },
        { id: "work", name: "公司研发" },
      ],
      activeProfileId: "default",
    },
    { isZh: true, isDesktop: true }
  );

  // Running session MUST sort before finished session even with older updated_at
  assert.equal(frozen[0].id, "session:r_live");
  assert.equal(frozen[1].id, "session:r_old");
  // Active profile is omitted from switch list; inactive profile is included
  assert.ok(!frozen.some((x) => x.id === "profile:default"));
  assert.ok(frozen.some((x) => x.id === "profile:work"));
  // Desktop-only actions present
  assert.ok(frozen.some((x) => x.id === "act:toggle_capsule"));

  // Multi-token fuzzy filtering preserves frozen relative order
  const hits = filterCommandPaletteItems(frozen, "设置 安全");
  assert.equal(hits.length, 1);
  assert.equal(hits[0].id, "tab:system");

  const webOnly = buildCommandPaletteItems({}, { isZh: false, isDesktop: false });
  assert.ok(!webOnly.some((x) => x.id === "act:toggle_capsule"));
});

test("classifyDesktopUpgradeGuard protects running tasks from abrupt restart", () => {
  assert.equal(classifyDesktopUpgradeGuard(false, true), "auto_silent");
  assert.equal(classifyDesktopUpgradeGuard(true, true), "confirm_running");
  assert.equal(classifyDesktopUpgradeGuard(false, false), "failed");
});

test("classifyAccountErrorLabels never falsely labels timeouts or errors as Rerouted", () => {
  assert.deepEqual(
    classifyAccountErrorLabels({ state: "error", rerouted: false, summary: "调用超时 (210s)" }, true),
    { statusText: "已超时", errBadge: "超时" }
  );
  assert.deepEqual(
    classifyAccountErrorLabels({ state: "error", rerouted: false, summary: "Request timeout" }, false),
    { statusText: "Timed out", errBadge: "Timeout" }
  );
  assert.deepEqual(
    classifyAccountErrorLabels({ state: "error", rerouted: false, summary: "HTTP 502 Bad Gateway" }, true),
    { statusText: "未完成", errBadge: "失败" }
  );
  assert.deepEqual(
    classifyAccountErrorLabels({ state: "error", rerouted: true, summary: "节点失败，已改道下一候选" }, true),
    { statusText: "已改道", errBadge: "改道" }
  );
});
