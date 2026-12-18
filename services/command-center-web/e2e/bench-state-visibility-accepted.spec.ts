// Passive WP-NORMAL measurement against an already running released Compose stack.
// This test never creates or mutates manufacturing state.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync, mkdirSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { performance } from "node:perf_hooks";

import { expect, test } from "@playwright/test";

type LotState = {
  lot_id: string;
  lifecycle_state: string;
  execution_state: string;
  hold_state: string;
  route_position: { visit_id: string; operation_class_id: string };
};

type FacilitySnapshot = {
  contract_version: "bff.facility-state.v1";
  meta: {
    as_of: string;
    freshness: string;
    revision: string;
    world: { world_id: string };
    sources: Array<{
      source: string;
      revision: string;
      as_of: string;
      freshness: string;
    }>;
  };
  facility: { equipment: Array<{ equipment_id: string }>; lots: LotState[] };
};

type ReleaseManifest = {
  schema: "cap.release-manifest/v1";
  release_id: string;
  source: { commit: string };
  service_images: Array<{ name: string; reference: string; digest: string }>;
};

const PROFILE = "HP-AILAB-01";
const MEASUREMENT_PROFILE = "MP-UI-STATE-VISIBILITY-01";
const WORKLOAD_PROFILE = "WP-NORMAL";

function required(name: string): string {
  const value = process.env[name]?.trim();
  if (!value) throw new Error(`${name} is required for accepted measurement`);
  return value;
}

function readJson<T>(file: string): T {
  return JSON.parse(readFileSync(file, "utf8")) as T;
}

function sha256(file: string): string {
  return createHash("sha256").update(readFileSync(file)).digest("hex");
}

function dockerReleaseBinding(
  composeProject: string,
  release: ReleaseManifest,
): {
  containerIds: string[];
  containerImageDigests: string[];
  cgroupParents: string[];
} {
  const containerIds = execFileSync(
    "docker",
    [
      "ps",
      "-aq",
      "--filter",
      `label=com.docker.compose.project=${composeProject}`,
    ],
    {
      // Docker labels are the runtime record and do not require re-rendering
      // Compose with credentials or environment files.
      cwd: process.cwd(),
      encoding: "utf8",
    },
  )
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (containerIds.length === 0)
    throw new Error("the measured Compose project has no containers");

  const inspected = JSON.parse(
    execFileSync("docker", ["inspect", ...containerIds], {
      cwd: process.cwd(),
      encoding: "utf8",
    }),
  ) as Array<{
    Config: { Image: string };
    HostConfig: { CgroupParent: string };
    RepoDigests?: string[];
  }>;
  const containerImageDigests = [
    ...new Set(inspected.flatMap((container) => container.RepoDigests ?? [])),
  ].sort();
  const missingImages = release.service_images
    .filter((image) => !containerImageDigests.includes(image.reference))
    .map((image) => image.name);
  if (missingImages.length > 0)
    throw new Error(
      `running Compose images do not match release ${release.release_id}: ${missingImages.join(", ")}`,
    );

  const cgroupParents = [
    ...new Set(inspected.map((container) => container.HostConfig.CgroupParent)),
  ].sort();
  if (
    inspected.some(
      (container) =>
        !container.HostConfig.CgroupParent.includes("cap-eval-16g.slice"),
    )
  )
    throw new Error(
      "every measured Compose container must be in cap-eval-16g.slice",
    );

  return { containerIds, containerImageDigests, cgroupParents };
}

function stateSignature(lot: LotState): string {
  return JSON.stringify([
    lot.lifecycle_state,
    lot.execution_state,
    lot.hold_state,
    lot.route_position.visit_id,
    lot.route_position.operation_class_id,
  ]);
}

function nearestRank(sorted: number[], percentile: number): number {
  const index = Math.min(
    sorted.length - 1,
    Math.max(0, Math.ceil((percentile / 100) * sorted.length) - 1),
  );
  return sorted[index] ?? Number.NaN;
}

test("accepted WP-NORMAL Twin-current-to-primary-view visibility p95", async ({
  browser,
  browserName,
}) => {
  test.skip(
    process.env["BENCH_MODE"] !== "acceptance",
    "Requires an explicitly authorized exclusive evaluation window and deployed release.",
  );
  expect(process.env["BENCH_BASE_URL"]).toMatch(/^http:\/\/127\.0\.0\.1:/);

  const repoRoot = path.resolve(process.cwd(), "../..");
  const benchmarkDefinition = readJson<{
    id: string;
    version: string;
    hardware_profile: string;
    measurement_profile: string;
    workload_profile: string;
    sampling: {
      warmup_samples: number;
      measured_samples: number;
      maximum_wait_seconds: number;
    };
  }>(path.join(repoRoot, "tools/profiles/records/BENCH-PERF-UI.json"));
  expect(benchmarkDefinition.id).toBe("BENCH-PERF-UI");
  expect(benchmarkDefinition.hardware_profile).toBe(PROFILE);
  expect(benchmarkDefinition.measurement_profile).toBe(MEASUREMENT_PROFILE);
  expect(benchmarkDefinition.workload_profile).toBe(WORKLOAD_PROFILE);
  const storageState = required("BENCH_STORAGE_STATE");
  const releasePath = required("BENCH_RELEASE_MANIFEST");
  const environmentPath = required("BENCH_ENVIRONMENT_MANIFEST");
  const composeProject = required("BENCH_COMPOSE_PROJECT");
  const worldId = required("BENCH_WORLD_ID");
  const release = readJson<ReleaseManifest>(releasePath);
  expect(release.schema).toBe("cap.release-manifest/v1");
  expect(release.service_images.length).toBeGreaterThan(0);

  const profileCheck = execFileSync(
    "python3",
    [path.join(repoRoot, "tools/profiles/profiles.py"), "check"],
    { cwd: repoRoot, encoding: "utf8" },
  );
  const hardwareCheck = execFileSync(
    "python3",
    [path.join(repoRoot, "tools/profiles/profiles.py"), "host", PROFILE],
    { cwd: repoRoot, encoding: "utf8" },
  );
  const envelopeCheck = execFileSync(
    "python3",
    [path.join(repoRoot, "tools/profiles/profiles.py"), "envelope", PROFILE],
    { cwd: repoRoot, encoding: "utf8" },
  );
  expect(
    execFileSync("systemctl", ["is-active", "cap-eval-16g.slice"], {
      encoding: "utf8",
    }).trim(),
  ).toBe("active");
  const releaseBinding = dockerReleaseBinding(
    composeProject,
    release,
    repoRoot,
  );

  const warmup = benchmarkDefinition.sampling.warmup_samples;
  const measured = benchmarkDefinition.sampling.measured_samples;
  const expectedSamples = warmup + measured;
  const context = await browser.newContext({
    baseURL: required("BENCH_BASE_URL"),
    storageState,
    ignoreHTTPSErrors: false,
  });
  const page = await context.newPage();
  const snapshots: FacilitySnapshot[] = [];
  let notifySnapshot: (() => void) | undefined;
  page.on("response", (response) => {
    if (!new URL(response.url()).pathname.endsWith("/v1/facility-state"))
      return;
    void response
      .json()
      .then((body: unknown) => {
        if (
          typeof body === "object" &&
          body !== null &&
          "contract_version" in body &&
          body.contract_version === "bff.facility-state.v1"
        ) {
          snapshots.push(body as FacilitySnapshot);
          notifySnapshot?.();
        }
      })
      .catch(() => undefined);
  });

  const waitForSnapshot = async (
    timeoutMs: number,
  ): Promise<FacilitySnapshot> => {
    const deadline = Date.now() + timeoutMs;
    while (snapshots.length === 0) {
      const remaining = deadline - Date.now();
      if (remaining <= 0)
        throw new Error("timed out waiting for BFF facility state");
      await new Promise<void>((resolve) => {
        const timer = setTimeout(() => {
          notifySnapshot = undefined;
          resolve();
        }, remaining);
        notifySnapshot = () => {
          clearTimeout(timer);
          notifySnapshot = undefined;
          resolve();
        };
      });
    }
    return snapshots.shift() as FacilitySnapshot;
  };

  try {
    await page.goto(`/overview?world_id=${encodeURIComponent(worldId)}`);
    await expect(
      page.getByRole("heading", { name: "Facility state" }),
    ).toBeVisible();
    await expect(page.getByText("Operator context")).toBeVisible();
    const provenance = page.locator("details.technical-details").first();
    await provenance.locator("summary").click();
    const twinRows = page.locator('table[aria-label="Sources"] tbody tr');
    const navigationTimeOrigin = await page.evaluate(
      () => performance.timeOrigin,
    );

    let previous: FacilitySnapshot | null = null;
    let lastAcceptedTwinRevision: string | null = null;
    let initialSnapshot: FacilitySnapshot | null = null;
    const measuredMs: number[] = [];
    const samples: Array<Record<string, unknown>> = [];
    const deadline =
      Date.now() + benchmarkDefinition.sampling.maximum_wait_seconds * 1000;

    while (samples.length < expectedSamples && Date.now() < deadline) {
      const snapshot = await waitForSnapshot(
        Math.max(1, deadline - Date.now()),
      );
      expect(snapshot.meta.world.world_id).toBe(worldId);
      expect(snapshot.meta.freshness).toBe("FRESH");
      expect(snapshot.contract_version).toBe("bff.facility-state.v1");
      const twin = snapshot.meta.sources.find((source) =>
        source.source.toLowerCase().includes("twin"),
      );
      expect(
        twin,
        "the authenticated BFF response must name its Twin source",
      ).toBeDefined();
      expect(twin?.freshness).toBe("FRESH");
      if (initialSnapshot === null) {
        initialSnapshot = snapshot;
        const activeLots = snapshot.facility.lots.filter(
          (lot) =>
            !["COMPLETED", "SCRAPPED", "CANCELLED"].includes(
              lot.lifecycle_state,
            ),
        );
        expect(snapshot.facility.equipment.length).toBeGreaterThanOrEqual(100);
        expect(activeLots.length).toBeGreaterThanOrEqual(1000);
      }

      if (
        previous === null ||
        twin?.revision ===
          previous.meta.sources.find((source) =>
            source.source.toLowerCase().includes("twin"),
          )?.revision
      ) {
        previous = snapshot;
        continue;
      }

      const priorLots = new Map(
        previous.facility.lots.map((lot) => [lot.lot_id, lot] as const),
      );
      const changedLot = snapshot.facility.lots.find((lot) => {
        const prior = priorLots.get(lot.lot_id);
        return (
          prior !== undefined && stateSignature(prior) !== stateSignature(lot)
        );
      });
      previous = snapshot;
      if (!changedLot || twin?.revision === lastAcceptedTwinRevision) continue;
      lastAcceptedTwinRevision = twin?.revision ?? null;

      const sourceEpochMs = Date.parse(twin?.as_of ?? "");
      expect(Number.isFinite(sourceEpochMs)).toBe(true);
      const sourceMonotonicMs = sourceEpochMs - navigationTimeOrigin;
      const card = page
        .locator(".lot-card")
        .filter({ hasText: changedLot.lot_id });
      await expect(
        card.getByText(changedLot.lifecycle_state, { exact: true }),
      ).toBeVisible();
      await expect(
        card.getByText(changedLot.execution_state, { exact: true }),
      ).toBeVisible();
      await expect(
        card.getByText(changedLot.hold_state, { exact: true }),
      ).toBeVisible();
      const sourceRow = twinRows.filter({ hasText: twin?.source ?? "" });
      await expect(sourceRow).toContainText(twin?.revision ?? "");
      const renderedMonotonicMs = await page.evaluate(() => performance.now());
      const elapsedMs = renderedMonotonicMs - sourceMonotonicMs;
      expect(
        elapsedMs,
        "the source timestamp cannot be in the future",
      ).toBeGreaterThanOrEqual(0);

      const sample = {
        index: samples.length + 1,
        phase: samples.length < warmup ? "WARMUP_DISCARDED" : "MEASURED",
        world_id: worldId,
        lot_id: changedLot.lot_id,
        bff_view_revision: snapshot.meta.revision,
        twin_source: twin?.source,
        twin_source_revision: twin?.revision,
        twin_source_as_of: twin?.as_of,
        lifecycle_state: changedLot.lifecycle_state,
        execution_state: changedLot.execution_state,
        hold_state: changedLot.hold_state,
        route_visit_id: changedLot.route_position.visit_id,
        operation_class_id: changedLot.route_position.operation_class_id,
        rendered_latency_ms: Math.round(elapsedMs * 10) / 10,
        within_threshold: elapsedMs <= 3000,
      };
      samples.push(sample);
      if (samples.length > warmup) measuredMs.push(elapsedMs);
    }

    const sorted = [...measuredMs].sort((a, b) => a - b);
    const enoughSamples = measuredMs.length === measured;
    const p95 = enoughSamples ? nearestRank(sorted, 95) : Number.NaN;
    const environmentDigest = sha256(environmentPath);
    const result = {
      schema: "cap.benchmark-run/WP-UI-002/v1",
      requirement: "NFR-PERF-005",
      benchmark: "BENCH-PERF-UI",
      release: {
        release_id: release.release_id,
        source_commit: release.source.commit,
        manifest_path: path.resolve(releasePath),
        manifest_sha256: sha256(releasePath),
        service_images: release.service_images,
      },
      environment: {
        manifest_path: path.resolve(environmentPath),
        manifest_sha256: environmentDigest,
        compose_project: composeProject,
        base_url: process.env["BENCH_BASE_URL"],
      },
      profiles: {
        hardware: PROFILE,
        measurement: MEASUREMENT_PROFILE,
        workload: WORKLOAD_PROFILE,
        profile_check: profileCheck.trim(),
        hardware_check: hardwareCheck.trim(),
        envelope_check: envelopeCheck.trim(),
        active_lots: initialSnapshot?.facility.lots.filter(
          (lot) =>
            !["COMPLETED", "SCRAPPED", "CANCELLED"].includes(
              lot.lifecycle_state,
            ),
        ).length,
        tools: initialSnapshot?.facility.equipment.length,
        running_container_ids: releaseBinding.containerIds,
        running_image_digests: releaseBinding.containerImageDigests,
        cgroup_parents: releaseBinding.cgroupParents,
      },
      measurement: {
        start: "Twin source as_of for the changed snapshot revision",
        end: "matching source revision and changed lot states visible in the primary overview DOM",
        browser: `${browserName} ${browser.version()}`,
        node: process.version,
        warmup_discarded: warmup,
        samples: measuredMs.length,
        maximum_wait_seconds: benchmarkDefinition.sampling.maximum_wait_seconds,
        unit: "ms",
        p50_ms: Math.round(nearestRank(sorted, 50) * 10) / 10,
        p95_ms: Math.round(p95 * 10) / 10,
        p99_ms: Math.round(nearestRank(sorted, 99) * 10) / 10,
        max_ms: Math.round((sorted.at(-1) ?? Number.NaN) * 10) / 10,
        threshold_ms: 3000,
        disposition: !enoughSamples
          ? "INSUFFICIENT_SAMPLES"
          : p95 <= 3000
            ? "PASS"
            : "FAIL",
      },
      host: {
        cpu: os.cpus()[0]?.model,
        logical_cpus: os.cpus().length,
        memory_bytes: os.totalmem(),
        platform: `${os.platform()} ${os.release()} ${os.arch()}`,
        node: process.version,
      },
      sample_records: samples,
      measured_at: new Date().toISOString(),
    };
    const outputDirectory = process.env["BENCH_OUT_DIR"] ?? "test-results";
    mkdirSync(outputDirectory, { recursive: true });
    writeFileSync(
      path.join(outputDirectory, "bench-ui-state-visibility-accepted.json"),
      `${JSON.stringify(result, null, 2)}\n`,
    );
    console.log(JSON.stringify(result));
    expect(samples).toHaveLength(expectedSamples);
    expect(p95).toBeLessThanOrEqual(3000);
  } finally {
    await context.close();
  }
});
