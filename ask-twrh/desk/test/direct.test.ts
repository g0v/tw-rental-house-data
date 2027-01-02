import { describe, expect, it } from "vitest";
import { guideFor, limits, rateVerdict } from "../src/direct";
import type { Env } from "../src/env";

describe("直接查詢的上限", () => {
  const l = { perMinute: 10, perDay: 300 };
  it("每分鐘與每日次數", () => {
    expect(rateVerdict(0, 0, l)).toBeNull();
    expect(rateVerdict(9, 299, l)).toBeNull();
    expect(rateVerdict(10, 50, l)).toContain("每分鐘");
    expect(rateVerdict(0, 300, l)).toContain("24 小時");
  });
  it("設定值壞掉時用預設", () => {
    expect(limits({} as Env)).toEqual({ rows: 300, perMinute: 10, perDay: 300 });
    expect(limits({ SQL_MAX_ROWS: "abc", SQL_PER_MINUTE: "0", SQL_PER_DAY: "50" } as Env)).toEqual({ rows: 300, perMinute: 10, perDay: 50 });
  });
  it("指南只帶守則的前三節，不帶報告格式", () => {
    const guide = guideFor({} as Env, "# 分析守則\n\n## 一、這份資料是什麼\n內容\n\n## 四、報告\n格式");
    expect(guide).toContain("## 一、這份資料是什麼");
    expect(guide).not.toContain("## 四、報告");
    expect(guide).toContain("最多回 300 列");
    expect(guide).toContain("沒有文字欄位與個人資料");
  });
});
