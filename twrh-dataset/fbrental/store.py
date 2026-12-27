'''fb-rental 在 bucket 與本機的位置。

上游把每日包丟進 incoming/fb-rental/（上傳帳號只能寫這個前綴）；fbingest 驗過才複製到
raw/fb-rental/，之後各步只讀 raw/。兩邊都不覆寫：重出的包檔名帶 .rN。'''
import os

from rental import artifacts

INCOMING_PREFIX = 'incoming/fb-rental/'
RAW_PREFIX = 'raw/fb-rental/'


def bucket():
    return os.environ.get('TWRH_RAW_BUCKET')


def work_dir(*parts):
    return os.path.join(artifacts.artifact_dir(), 'fbrental', *parts)


def list_keys(s3, bucket_name, prefix):
    keys = {}
    for page in s3.get_paginator('list_objects_v2').paginate(Bucket=bucket_name, Prefix=prefix):
        for obj in page.get('Contents') or []:
            keys[obj['Key'][len(prefix):]] = obj['Size']
    return keys


def exists(s3, bucket_name, key):
    # 用 list 不用 head：只有前綴 list 權限的 role 對不存在的 key 做 head 會拿到 403 而不是 404
    found = s3.list_objects_v2(Bucket=bucket_name, Prefix=key, MaxKeys=1).get('Contents') or []
    return any(obj['Key'] == key for obj in found)
