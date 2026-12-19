# A6：GitHub Actions build & push ECR（「push 即 deploy」閉環）。
# OIDC 免長期金鑰：GitHub 的 token 換 AWS 臨時憑證，trust 鎖定本 repo 的
# master branch。角色只能推兩個 ECR repo，無其他權限。
# schedule 拉 :latest，故 CI push 完成＝下一場 02:10 生效。

data "aws_caller_identity" "current" {}

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
  # GitHub 的 CA thumbprint；AWS 現已改用信任庫驗證，此值僅為 API 必填
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1"]
}

resource "aws_iam_role" "ci_ecr_push" {
  name = "twrh-ci-ecr-push${var.name_suffix}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = aws_iam_openid_connect_provider.github.arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
          "token.actions.githubusercontent.com:sub" = "repo:g0v/tw-rental-house-data:ref:refs/heads/master"
        }
      }
    }]
  })
}

resource "aws_iam_role_policy" "ci_ecr_push" {
  name = "ecr-push"
  role = aws_iam_role.ci_ecr_push.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ecr:GetAuthorizationToken"]
        Resource = ["*"]
      },
      {
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability",
          "ecr:CompleteLayerUpload",
          "ecr:InitiateLayerUpload",
          "ecr:PutImage",
          "ecr:UploadLayerPart",
          "ecr:BatchGetImage",
          "ecr:GetDownloadUrlForLayer",
        ]
        Resource = [
          aws_ecr_repository.crawler.arn,
          aws_ecr_repository.publisher.arn,
        ]
      },
    ]
  })
}

output "ci_ecr_push_role_arn" {
  value = aws_iam_role.ci_ecr_push.arn
}

# 穩態監控（2026-10-01 拍板、2026-12 落地）：GitHub Actions 的每日巡檢（quality-watch）與
# 紅燈分診用的唯讀角色。只能讀 manifests／logs 兩個前綴、列 bucket、讀兩個 log group、
# 看 ECS task 狀態——沒有任何寫入、沒有 run-task；補救動作仍由維護者授權後另外做。
# 資料分區（parsed／snapshot／raws…）刻意不給讀：分診只看 manifest 與 log，要動資料回到本機。
resource "aws_iam_role" "ci_ops_readonly" {
  name = "twrh-ci-ops-readonly${var.name_suffix}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = aws_iam_openid_connect_provider.github.arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
          "token.actions.githubusercontent.com:sub" = "repo:g0v/tw-rental-house-data:ref:refs/heads/master"
        }
      }
    }]
  })
}

resource "aws_iam_role_policy" "ci_ops_readonly" {
  name = "ops-readonly"
  role = aws_iam_role.ci_ops_readonly.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = [aws_s3_bucket.raw.arn]
      },
      {
        Effect = "Allow"
        Action = ["s3:GetObject"]
        Resource = [
          "${aws_s3_bucket.raw.arn}/manifests/*",
          "${aws_s3_bucket.raw.arn}/logs/*",
        ]
      },
      {
        Effect = "Allow"
        Action = [
          "logs:DescribeLogStreams",
          "logs:GetLogEvents",
          "logs:FilterLogEvents",
        ]
        Resource = [
          "${aws_cloudwatch_log_group.crawler.arn}:*",
          "${aws_cloudwatch_log_group.publisher.arn}:*",
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["ecs:ListTasks", "ecs:DescribeTasks"]
        Resource = ["*"]
      },
    ]
  })
}

output "ci_ops_readonly_role_arn" {
  value = aws_iam_role.ci_ops_readonly.arn
}
