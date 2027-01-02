import { describe, expect, it } from "vitest";
import { cookie, sign, verify } from "../src/session";
import { adminEmails, canSee, hasAgreed, normEmail, type User } from "../src/ledger";
import { TERMS_VERSION } from "../src/terms";

describe("登入 cookie", () => {
  it("簽過的讀得回來；改過、過期、別把鑰匙簽的都不認", async () => {
    const token = await sign({ email: "a@example.com", exp: Date.now() + 60_000 }, "s3cret");
    expect((await verify<{ email: string; exp: number }>(token, "s3cret"))?.email).toBe("a@example.com");
    expect(await verify(token, "other")).toBeNull();
    expect(await verify(token + "x", "s3cret")).toBeNull();
    const [payload, sig] = token.split(".");
    const forged = btoa(JSON.stringify({ email: "admin@example.com", exp: Date.now() + 60_000 })).replace(/=+$/, "");
    expect(await verify(`${forged}.${sig}`, "s3cret")).toBeNull();
    expect(await verify(`${payload}.${sig}.extra`, "s3cret")).toBeNull();
    expect(await verify(await sign({ email: "a@example.com", exp: Date.now() - 1 }, "s3cret"), "s3cret")).toBeNull();
    expect(await verify(undefined, "s3cret")).toBeNull();
    expect(await verify(token, "")).toBeNull();
  });
  it("從 Cookie 標頭取值", () => {
    const request = new Request("https://x/", { headers: { Cookie: "a=1; __Host-desk=abc.def; b=2" } });
    expect(cookie(request, "__Host-desk")).toBe("abc.def");
    expect(cookie(request, "desk")).toBeUndefined();
  });
});

describe("權限", () => {
  const user = (over: Partial<User> = {}): User => ({
    email: "p@example.com", role: "partner", active: 1, added_at: "", added_by: null, agreed_version: TERMS_VERSION, agreed_at: "", ...over,
  });
  it("合作夥伴只看得到自己的案件，管理員看全部", () => {
    expect(canSee(user(), { email: "p@example.com" })).toBe(true);
    expect(canSee(user(), { email: "P@Example.com " })).toBe(true);
    expect(canSee(user(), { email: "other@example.com" })).toBe(false);
    expect(canSee(user({ role: "admin" }), { email: "other@example.com" })).toBe(true);
  });
  it("約定改版後要重新同意", () => {
    expect(hasAgreed(user())).toBe(true);
    expect(hasAgreed(user({ agreed_version: "2026-01-01" }))).toBe(false);
    expect(hasAgreed(user({ agreed_version: null }))).toBe(false);
  });
  it("管理員名單與 email 正規化", () => {
    expect(adminEmails({ ADMIN_EMAILS: " DDIO@ddio.io, x@y.z ," })).toEqual(["ddio@ddio.io", "x@y.z"]);
    expect(normEmail("  A@B.C ")).toBe("a@b.c");
  });
});
