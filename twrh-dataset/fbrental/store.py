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
