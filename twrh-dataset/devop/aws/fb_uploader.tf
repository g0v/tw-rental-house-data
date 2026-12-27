# 臉書租屋社團每日資料包的上傳帳號（2026-12-26 拍板：給擷取端一組只有它能用的上傳權限，不限時間）。
# 擷取端每天把 fb-rental-<date>.zip 放到 incoming/fb-rental/，由本 repo 的流程接手；不再經 email。
# - 只能寫 incoming/fb-rental/*，以及列出這個前綴（確認自己傳上去了）。不能讀回、不能刪、碰不到其他前綴。
# - 同 key 重傳會成為新版本（bucket 已開 versioning，舊版本留 30 天），不會無聲蓋掉。
# - 金鑰不進 terraform state：由維護者手動建、親手交給擷取端（不走 email）：
#     aws iam create-access-key --user-name twrh-fb-uploader
#   停用：aws iam update-access-key --user-name twrh-fb-uploader --access-key-id <id> --status Inactive

resource "aws_iam_user" "fb_uploader" {
  name = "twrh-fb-uploader"
}

resource "aws_iam_user_policy" "fb_uploader" {
  name = "fb-rental-incoming-upload"
  user = aws_iam_user.fb_uploader.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = ["${aws_s3_bucket.raw.arn}/incoming/fb-rental/*"]
      },
      {
        Effect    = "Allow"
        Action    = ["s3:ListBucket"]
        Resource  = [aws_s3_bucket.raw.arn]
        Condition = { StringLike = { "s3:prefix" = ["incoming/fb-rental/*"] } }
      },
    ]
  })
}
