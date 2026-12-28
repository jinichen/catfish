import { describe, expect, it } from "vitest";
import { cronPhase, scheduleLabel } from "./cronState";

describe("cronPhase", () => {
  it("跑完的一次性任务是已完成, 不是已暂停", () => {
    expect(cronPhase({ enabled: false, state: "completed", last_status: "ok" })).toBe("done");
    expect(cronPhase({ enabled: false, state: "completed", last_status: "delivery_failed" })).toBe("done");
  });
  it("跑完但失败了要说没做成", () => {
    expect(cronPhase({ enabled: false, state: "completed", last_status: "error" })).toBe("failed");
    expect(cronPhase({ enabled: false, state: "completed", last_status: "cancelled" })).toBe("failed");
    expect(cronPhase({ enabled: false, state: "error", last_status: null })).toBe("failed");
  });
  it("员工停掉的还是已暂停, 哪怕上次失败", () => {
    expect(cronPhase({ enabled: false, state: "paused", last_status: "error" })).toBe("paused");
    expect(cronPhase({ enabled: false, state: "scheduled", last_status: null })).toBe("paused");
  });
  it("还在跑的不受影响", () => {
    expect(cronPhase({ enabled: true, state: "scheduled", last_status: "error" })).toBe("active");
  });
});

describe("scheduleLabel", () => {
  it("一次性任务只留时间, 其余原样", () => {
    expect(scheduleLabel({ schedule_display: "once at 2026-12-28 16:00" })).toBe("2026-12-28 16:00");
    expect(scheduleLabel({ schedule_display: "0 9 * * 1-5" })).toBe("0 9 * * 1-5");
    expect(scheduleLabel({})).toBe("—");
  });
});
