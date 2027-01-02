/** 合作約定。改內容就改 TERMS_VERSION：所有人下次使用前要重新同意。全文也在 docs/ask-twrh-plan.md 附錄一。 */
export const TERMS_VERSION = "2027-01-02";

export const TERMS: { title: string; body: string | string[] }[] = [
  { title: "用途", body: "本工具提供給合作夥伴，用於租屋市場的統計與研究。" },
  { title: "資料內容", body: "可查詢的資料包含未公開的欄位，其中有刊登者自行公開的姓名、電話與貼文原文。" },
  {
    title: "不可以做的事",
    body: [
      "用這些資料聯絡刊登者或任何當事人。",
      "建立個人名單，或把資料與其他來源比對以辨識特定人。",
      "把含個資的原始資料轉給第三方，或公開發表可辨識個人的內容。",
    ],
  },
  { title: "發表", body: "統計結果可以發表，請註明資料來源。標示「未經人工確認」的報告是 AI 產出的初稿，引用前請自行查核或與我們確認。" },
  { title: "帳號", body: "以個人 Google 帳號登入，不與他人共用。" },
  { title: "紀錄", body: "提問與分析過程會完整記錄，用於改善工具與查核問題。分析由 Anthropic 的 AI 服務處理，過程中的資料會傳送到該服務。" },
  { title: "當事人請求", body: "若有當事人要求刪除或停止使用其資料，我們會從資料中排除；已取得相關結果的合作夥伴，請配合不再使用。" },
  { title: "終止", body: "違反本約定時，我們會停用帳號。" },
];

export const CONTACT_EMAIL = "open-tw-rental-house@ddio.io";
