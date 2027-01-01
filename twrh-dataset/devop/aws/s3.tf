# raw bucket（us-west-2，命名沿用 twrh-w1 的區域後綴慣例）：
# - raw/<vendor>/<YYYY-MM>.tar.zst：3-1 界線日前的 housekeep 月包（拍板：不回整，
#   維持原格式、僅 debug 價值）＋同名 index json
# - raw/<vendor>/<YYYY-MM-DD>.tar.zst＋.index.jsonl：3-1 起 rawpack 的日包
#   （方案 A：finalize 單包、重寫即覆蓋）
# - archive/：archivehistory tar／EFS 長期封存——無 expiration、刪除永遠人工
# - logs/<date>/*.gz：orchestrate finalize 歸檔的完整爬取 log（ship_logs）
# lifecycle（set-once，非排程 job；2026-09-03 拍板）：
#   raw/ 30 天轉 Glacier IR、365 天過期——個資／著作權暴露面從永存變有界；
#   更早歷史以 normalized 分區＋公開 zip 為準。logs/ 30 天過期（2026-08-31 拍板）。
# DeleteObject 仍不授予任何角色（lifecycle 過期不需要它）。
# versioning（2026-09-09 維護者拍板，推翻 09-03「不開」）：防誤覆蓋／誤刪——09-07
# rawcutover dry-run 蓋掉 2026-08 月包的事故若有 versioning 只是還原一個版本。
# 非當前版本 30 天過期、孤兒 delete marker 清掉，成本有界；raw/ 365 天過期後
# 留下的 delete marker 也由此清。

resource "aws_s3_bucket" "raw" {
  bucket = "twrh-w2"
}

resource "aws_s3_bucket_versioning" "raw" {
  bucket = aws_s3_bucket.raw.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "raw" {
  bucket     = aws_s3_bucket.raw.id
  depends_on = [aws_s3_bucket_versioning.raw]
  rule {
    id     = "noncurrent-versions-30d"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 30
    }
  }
  rule {
    id     = "expired-delete-markers"
    status = "Enabled"
    filter {}
    expiration {
      expired_object_delete_marker = true
    }
  }
  rule {
    id     = "expire-logs-30d"
    status = "Enabled"
    filter {
      prefix = "logs/"
    }
    expiration {
      days = 30
    }
  }
  rule {
    id     = "raw-glacier-ir-30d-expire-365d"
    status = "Enabled"
    filter {
      prefix = "raw/"
    }
    transition {
      days          = 30
      storage_class = "GLACIER_IR"
    }
    expiration {
      days = 365
    }
  }
  rule {
    # S3c 總表日檔：15 MB／天、可由月檢查點＋snapshot 重放，留兩週即可；monthly/ 永久
    id     = "expire-latest-daily-14d"
    status = "Enabled"
    filter {
      prefix = "latest/591/daily/"
    }
    expiration {
      days = 14
    }
  }
}

resource "aws_s3_bucket_public_access_block" "raw" {
  bucket                  = aws_s3_bucket.raw.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# crawler task role（workbench／排程任務共用）：raw prefix 讀寫，無刪除
resource "aws_iam_role_policy" "crawler_raw_upload" {
  name = "raw-offload-upload"
  role = aws_iam_role.crawler_task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = ["s3:PutObject", "s3:GetObject"]
        Resource = [
          "${aws_s3_bucket.raw.arn}/raw/*",
          # housekeep.sh 的 HouseTS 歸檔（archivehistory tgz）
          "${aws_s3_bucket.raw.arn}/archive/*",
          # orchestrate finalize 的爬取 log 歸檔（ship_logs，30 天 lifecycle）
          "${aws_s3_bucket.raw.arn}/logs/*",
          # 1-2 觀測層 manifest（manifest command 日日上傳，重跑覆蓋）
          "${aws_s3_bucket.raw.arn}/manifests/*",
          # Phase 4 分區檔（artifactpack）：4a list stub、4b parsed parquet，
          # 一輪一檔、key 帶 run id，正常永不覆蓋
          "${aws_s3_bucket.raw.arn}/list/*",
          "${aws_s3_bucket.raw.arn}/parsed/*",
          # 4d deal events（一輪一檔）、4c snapshot（一天一檔，final 覆寫 provisional）
          "${aws_s3_bucket.raw.arn}/deals/*",
          "${aws_s3_bucket.raw.arn}/snapshot/*",
          # S3c 全戶最新狀態總表：daily/ 一天一檔（同 key 重跑覆寫）、monthly/ 每月 1 日檢查點
          "${aws_s3_bucket.raw.arn}/latest/*",
          # schema 1.0 價格帳檢查點（rental/pricehist.py）：snapshotfold 上線那一晚與 export 的
          # 例外路徑讀寫；一個 as-of 日一檔、同 key 已存在不覆蓋
          "${aws_s3_bucket.raw.arn}/pricehist/*",
        ]
      },
      # schema 1.1：月包併入臉書租屋社團的列，export 讀該月的日包（raw/fb-rental/，上面已含）
      # 與抽取結果。只讀；寫入仍只有 twrh-fb task（fb_daily.tf）
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = ["${aws_s3_bucket.raw.arn}/fbrental/extract/*"]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = [aws_s3_bucket.raw.arn]
      },
      # M2 fallback：annual-dump 由 workbench 直載（本機跑受限家用上行頻寬）
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = ["arn:aws:s3:::twrh/misc/annual-dump/*"]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = ["arn:aws:s3:::twrh"]
      },
    ]
  })
}

output "raw_bucket" {
  value = aws_s3_bucket.raw.bucket
}
