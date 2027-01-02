#!/usr/bin/env python
"""替 twrh-ask-dataquery 的公開網址補第二條放行：lambda:InvokeFunction，只限經由網址進來的呼叫。

AWS 自 2025-10 起要求公開網址同時有 InvokeFunctionUrl 與 InvokeFunction 兩條資源政策；
第一條在 ask_twrh.tf，這一條要 AWS provider 6 才寫得出來。已經有就不動。函式重建後要重跑。

    AWS_PROFILE=twrh poetry run python devop/aws/ask-twrh-url-permission.py
"""
import boto3
from botocore.exceptions import ClientError

FUNCTION = 'twrh-ask-dataquery'
SID = 'FunctionURLInvokeAllowPublicAccess'

client = boto3.client('lambda', region_name='us-west-2')
try:
    client.add_permission(
        FunctionName=FUNCTION, StatementId=SID, Action='lambda:InvokeFunction',
        Principal='*', InvokedViaFunctionUrl=True)
    print('added', SID)
except ClientError as exc:
    if exc.response['Error']['Code'] != 'ResourceConflictException':
        raise
    print('already there', SID)
