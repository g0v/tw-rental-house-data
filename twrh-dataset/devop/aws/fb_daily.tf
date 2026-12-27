# 臉書租屋社團日包的無人值守流程（twrhctl fbdaily）：收件 → 抽取（語言模型）→ 結果上 S3。
# 同一顆 crawler image、獨立的 task 家族與 role：
# - 模型 API 金鑰只注入這個 task（爬蟲 task 拿不到）；role 只碰臉書的三個前綴。
# - 家族名不同，run-cloud.sh「crawler task 在跑就不起」的檢查不會被它擋住。
# 一天排兩次：第一次收件並送出抽取；批次沒跑完或包晚到，第二次接著做，過了中午還沒好才示警。
# 金鑰由人工填：aws ssm put-parameter --name /twrh/anthropic-api-key --type SecureString --overwrite --value <key>

resource "aws_iam_role" "fb_task" {
  name               = "twrh-fb-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "fb_task_s3" {
  name = "fb-rental-ingest-extract"
  role = aws_iam_role.fb_task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = ["${aws_s3_bucket.raw.arn}/incoming/fb-rental/*"]
      },
      {
        # 無刪除；不覆寫由程式保證（先查再寫），bucket 有 versioning 兜底
        Effect = "Allow"
        Action = ["s3:PutObject", "s3:GetObject"]
        Resource = [
          "${aws_s3_bucket.raw.arn}/raw/fb-rental/*",
          "${aws_s3_bucket.raw.arn}/fbrental/*",
        ]
      },
      {
        Effect    = "Allow"
        Action    = ["s3:ListBucket"]
        Resource  = [aws_s3_bucket.raw.arn]
        Condition = { StringLike = { "s3:prefix" = ["incoming/fb-rental/*", "raw/fb-rental/*", "fbrental/*"] } }
      },
    ]
  })
}

resource "aws_ecs_task_definition" "fb" {
  lifecycle {
    create_before_destroy = true
  }

  family                   = "twrh-fb"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 1024
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.fb_task.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "ARM64"
  }

  volume {
    name = "shared"
    efs_volume_configuration {
      file_system_id     = aws_efs_file_system.shared.id
      transit_encryption = "ENABLED"
    }
  }

  container_definitions = jsonencode([{
    name      = "fb"
    image     = "${aws_ecr_repository.crawler.repository_url}:latest"
    essential = true
    command   = ["poetry", "run", "python", "-m", "twrhctl", "fbdaily"]
    environment = [
      { name = "TZ", value = "Asia/Taipei" },
      { name = "TWRH_RAW_BUCKET", value = aws_s3_bucket.raw.bucket },
      # 續跑用的批次狀態與跨日快取放 EFS（/data/artifacts/fbrental/）
      { name = "TWRH_ARTIFACT_DIR", value = "/data/artifacts" },
      { name = "AWS_DEFAULT_REGION", value = var.region },
      { name = "PYTHONUNBUFFERED", value = "1" },
    ]
    secrets = [
      { name = "SLACK_WEBHOOK_URL", valueFrom = aws_ssm_parameter.secrets["slack-webhook"].arn },
      { name = "ANTHROPIC_API_KEY", valueFrom = aws_ssm_parameter.secrets["anthropic-api-key"].arn },
    ]
    mountPoints = local.mount_points
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.crawler.name
        awslogs-region        = var.region
        awslogs-stream-prefix = "fb"
      }
    }
  }])
}

resource "aws_scheduler_schedule" "fb_daily" {
  count                        = var.enable_fb_schedule ? 1 : 0
  name                         = "twrh-fb-daily"
  schedule_expression          = var.fb_schedule
  schedule_expression_timezone = "Asia/Taipei"
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = aws_ecs_cluster.twrh.arn
    role_arn = aws_iam_role.scheduler.arn
    ecs_parameters {
      task_definition_arn = aws_ecs_task_definition.fb.arn
      launch_type         = "FARGATE"
      network_configuration {
        subnets          = data.aws_subnets.default.ids
        security_groups  = [aws_security_group.task.id]
        assign_public_ip = true
      }
    }
  }
}
