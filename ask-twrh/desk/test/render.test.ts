import { describe, expect, it } from "vitest";
import { renderMarkdown } from "../src/render";

const BASE = "https://ask-twrh.ddio.io";
const html = (md: string) => renderMarkdown(md, "q-abc", BASE, ["fig-1.png", "method.md"]);

describe("報告轉成網頁", () => {
  const attacks = [
    "[x](javascript:alert`1` 't')", "[a [b] c](javascript:alert(1))", "[x][r]\n\n[r]: javascript:alert(1)",
    "![x](//evil.example/a.png 't')", "[![a](https://evil.example/i.png)](https://evil.example/)",
    "<script>alert(1)</script>", "<img src=x onerror=alert(1)>", "<a href='javascript:alert(1)'>x</a>",
    "<svg/onload=alert(1)>", "[x](data:text/html,<script>alert(1)</script>)", "<iframe src=//evil.example></iframe>",
    "[x](JaVaScRiPt:alert(1))", "[x](&#106;avascript:alert(1))", "[x](java\tscript:alert(1))",
    "<https://evil.example/x>", "https://evil.example/autolink", "www.evil.example",
    "[x](vbscript:msgbox(1))", "``<script>``<script>alert(1)</script>",
  ];
  for (const md of attacks) {
    it(JSON.stringify(md), () => {
      const out = html(md);
      expect(out).not.toMatch(/<(script|img|svg|iframe|object|embed|style|link|meta|form|input)\b/i);
      expect(out).not.toMatch(/href="(?!https:\/\/|#)/i);
      expect(out).not.toMatch(/\son\w+\s*=/i.source.startsWith("\\s") ? /<[^>]*\son\w+\s*=/i : /x^/);
      expect(out).not.toMatch(/(href|src)="[^"]*evil\.example/i);
    });
  }
  it("合格的內容正常呈現", () => {
    const out = html("## 結論\n\n![圖一](fig-1.png)\n\n[物件](https://rent.591.com.tw/1)\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n租金 < 10000");
    expect(out).toContain('<img src="https://ask-twrh.ddio.io/files/q-abc/fig-1.png" alt="圖一">');
    expect(out).toContain('<a href="https://rent.591.com.tw/1" rel="noopener noreferrer">物件</a>');
    expect(out).toContain("<table>");
    expect(out).toContain("<h2>結論</h2>");
  });
});
