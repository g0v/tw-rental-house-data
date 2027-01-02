# 問問開租（docs/ask-twrh-plan.md）的資料查詢：Lambda 內嵌 DuckDB，唯讀查工作 bucket，
# 對外是帶密鑰的 MCP 端點（function URL），只給分析員 agent 用。
# - 沒人問就不花錢；同時最多 2 個執行個體（燒錢上限）。
# - role 只能讀下列幾個前綴，沒有任何寫入。
# - 密鑰放 SSM（值人工填；還是 CHANGEME 時端點一律拒絕）。
# 上線順序：先 apply（建 ECR、role、SSM 佔位）→ ask-twrh-deploy workflow 推 image →
# 填密鑰 → apply -var enable_ask_twrh_lambda=true（Lambda 要 image 先在 ECR 才建得起來）。

variable "enable_ask_twrh_lambda" {
  description = "建立問問開租的資料查詢 Lambda（image 推上 ECR 之後才開）"
  type        = bool
  default     = false
}

locals {
  ask_dataquery_name     = "twrh-ask-dataquery"
  ask_dataquery_prefixes = ["snapshot/", "latest/", "deals/", "fbrental/", "ask-twrh/"]
}

resource "aws_ecr_repository" "ask_dataquery" {
  name                 = local.ask_dataquery_name
  image_tag_mutability = "MUTABLE"
}

resource "aws_ecr_lifecycle_policy" "ask_dataquery" {
  repository = aws_ecr_repository.ask_dataquery.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "keep last 5 images"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 5 }
      action       = { type = "expire" }
    }]
  })
}

resource "aws_cloudwatch_log_group" "ask_dataquery" {
  name              = "/aws/lambda/${local.ask_dataquery_name}"
  retention_in_days = 30
}

resource "aws_ssm_parameter" "ask_dataquery_token" {
  name  = "/twrh/ask-twrh-dataquery-token"
  type  = "SecureString"
  value = "CHANGEME"
  lifecycle {
    ignore_changes = [value]
  }
}

resource "aws_iam_role" "ask_dataquery" {
  name = "${local.ask_dataquery_name}${var.name_suffix}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "ask_dataquery" {
  name = "read-only"
  role = aws_iam_role.ask_dataquery.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = ["${aws_cloudwatch_log_group.ask_dataquery.arn}:*"]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = [for p in local.ask_dataquery_prefixes : "${aws_s3_bucket.raw.arn}/${p}*"]
      },
      {
        Effect    = "Allow"
        Action    = ["s3:ListBucket"]
        Resource  = [aws_s3_bucket.raw.arn]
        Condition = { StringLike = { "s3:prefix" = [for p in local.ask_dataquery_prefixes : "${p}*"] } }
      },
      {
        Effect   = "Allow"
        Action   = ["ssm:GetParameter"]
        Resource = [aws_ssm_parameter.ask_dataquery_token.arn]
      },
    ]
  })
}

resource "aws_lambda_function" "ask_dataquery" {
  count         = var.enable_ask_twrh_lambda ? 1 : 0
  function_name = local.ask_dataquery_name
  role          = aws_iam_role.ask_dataquery.arn
  package_type  = "Image"
  image_uri     = "${aws_ecr_repository.ask_dataquery.repository_url}:latest"
  architectures = ["arm64"]
  memory_size   = 3008
  timeout       = 120
  # 同時最多 2 個：被灌爆時的花費上限
  reserved_concurrent_executions = 2

  ephemeral_storage {
    size = 2048
  }

  environment {
    variables = {
      ASK_TWRH_ROOT          = "s3://${aws_s3_bucket.raw.bucket}"
      ASK_TWRH_S3_REGION     = var.region
      ASK_TWRH_TOKEN_PARAM   = aws_ssm_parameter.ask_dataquery_token.name
      ASK_TWRH_SCRATCH_DIR   = "/tmp"
      ASK_TWRH_MEMORY_LIMIT  = "2GB"
      ASK_TWRH_QUERY_TIMEOUT = "90"
    }
  }

  depends_on = [aws_cloudwatch_log_group.ask_dataquery]

  lifecycle {
    # image 由 ask-twrh-deploy workflow 更新（update-function-code），terraform 不追版本
    ignore_changes = [image_uri]
  }
}

resource "aws_lambda_function_url" "ask_dataquery" {
  count              = var.enable_ask_twrh_lambda ? 1 : 0
  function_name      = aws_lambda_function.ask_dataquery[0].function_name
  authorization_type = "NONE" # 驗證在程式裡（Bearer 密鑰）；MCP 用戶端不會簽 SigV4
}

# 公開網址（驗證方式 NONE）要函式自己的資源政策放行才叫得到，terraform 不會代加；
# 2025-10 起 AWS 要求 InvokeFunctionUrl 與 InvokeFunction 兩條都有（第二條見下）。擋人的是程式裡的密鑰。
resource "aws_lambda_permission" "ask_dataquery_url" {
  count                  = var.enable_ask_twrh_lambda ? 1 : 0
  statement_id           = "FunctionURLAllowPublicAccess"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.ask_dataquery[0].function_name
  principal              = "*"
  function_url_auth_type = "NONE"
}

# 第二條（lambda:InvokeFunction，限經由網址進來）要 AWS provider 6 才寫得出來，這裡還在 5：
# 先用 ask-twrh-url-permission.py 加，provider 升版後搬進來。

output "ask_dataquery_url" {
  value = var.enable_ask_twrh_lambda ? aws_lambda_function_url.ask_dataquery[0].function_url : null
}

# CI：推這顆 image、更新這支 Lambda 的程式碼（只限這兩樣）
resource "aws_iam_role_policy" "ci_ask_dataquery" {
  name = "ask-dataquery-deploy"
  role = aws_iam_role.ci_ecr_push.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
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
        Resource = [aws_ecr_repository.ask_dataquery.arn]
      },
      {
        Effect   = "Allow"
        Action   = ["lambda:GetFunction", "lambda:UpdateFunctionCode"]
        Resource = ["arn:aws:lambda:${var.region}:${data.aws_caller_identity.current.account_id}:function:${local.ask_dataquery_name}"]
      },
    ]
  })
}
