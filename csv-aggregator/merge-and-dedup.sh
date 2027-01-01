#!/bin/bash

set -e

# change to the directory that contains this script
cd "$(dirname "$0")"

# directory that contains all raw zip files, say, [202501][CSV][Raw] TW-Rental-Data.zip
sourceDir=$1

# result name, say, 2025Q1, the result will be
# 1. [2025Q1][CSV][Raw] TW-Rental-Data.zip
# 2. [2025Q1][CSV][[Deduplicated] TW-Rental-Data.zip
targetName=$2

# exit if sourceDir or targetName is not specified
if [ -z "$sourceDir" ] || [ -z "$targetName" ]; then
  echo "Usage: $0 <sourceDir> <targetName>"
  exit 1
fi

# unzip files to a temp directory
tempDir=`mktemp -d`

# remove tempDir at the end
trap "rm -rf $tempDir" EXIT

# file in zip may contain space
mkdir $tempDir/raw $tempDir/result $tempDir/tw-rental-data $tempDir/meta
IFS=$'\n'
nZip=0
for file in `ls $sourceDir/*.zip`; do
  unzip "$file" -d $tempDir/raw
  nZip=$((nZip + 1))
  # move aaa dir to $tempDir/raw if not existed
  if [ ! -d "$tempDir/tw-rental-data/編碼表" ]; then
    mv $tempDir/raw/tw-rental-data/編碼表 $tempDir/tw-rental-data
  else
    rm -rf $tempDir/raw/tw-rental-data/編碼表
  fi
  # schema 1.0 的月包帶 _meta.json：每包同名，先收走，免得下一包解壓時撞檔
  if [ -f "$tempDir/raw/tw-rental-data/_meta.json" ]; then
    mv "$tempDir/raw/tw-rental-data/_meta.json" "$tempDir/meta/$nZip.json"
  fi
done
unset IFS

mv $tempDir/raw/tw-rental-data/*-raw.csv $tempDir/raw

# 全部是 1.x 且同一版 → 該版的合併與去重；全部是 0.3 → 照舊；混在一起不能併（欄位表不同）
nMeta=$(ls $tempDir/meta | wc -l)
if [ "$nMeta" != 0 ] && [ "$nMeta" != "$nZip" ]; then
  echo "!!! $nZip 個月包裡只有 $nMeta 個是 schema 1.0，欄位表不同不能合併"
  echo "    往新版對齊：舊月份以 twrhctl export --schema <新版> 重出後再併（docs/schema-1.0-draft.md §3.12）"
  exit 3
fi

if [ "$nMeta" = 0 ]; then
  cp merge-multiple.sql $tempDir
  echo "Merge files..."
  (cd $tempDir; clickhouse local --queries-file merge-multiple.sql)
else
  # 各月包要同一版（1.0 與 1.1 的欄位表不同）；--version-of 遇到不一致會印原因、exit 3
  version=$(python3 meta.py --version-of $tempDir/meta/*.json) || exit 3
  [ -f "merge-raw-$version.sql" ] && [ -f "dedup-$version.sql" ] || { echo "!!! 不認得資料集版本 $version"; exit 1; }
  cp merge-raw-$version.sql dedup-$version.sql $tempDir
  echo "Merge files... (schema $version)"
  (cd $tempDir; clickhouse local --queries-file merge-raw-$version.sql; \
    ln -s result/raw.csv dedup-in.csv; clickhouse local --queries-file dedup-$version.sql)
fi

ls -l $tempDir/result/raw.csv
ls -l $tempDir/result/deduplicated.csv

# 20xxQn → 20xx-Qn；年度包 20xx 原樣
period=$(echo "$targetName" | sed -E 's/^([0-9]{4})(Q[1-4])$/\1-\2/')

mv $tempDir/result/raw.csv "$tempDir/tw-rental-data/${targetName}-raw.csv"
if [ "$nMeta" != 0 ]; then
  python3 meta.py --kind raw --period "$period" --csv "$tempDir/tw-rental-data/${targetName}-raw.csv" \
    --out $tempDir/tw-rental-data/_meta.json $tempDir/meta/*.json
fi
(cd $tempDir; zip -r "[$targetName][CSV][Raw] TW-Rental-Data.zip" tw-rental-data; mv tw-rental-data/*.csv ./result)

mv $tempDir/result/deduplicated.csv "$tempDir/tw-rental-data/$targetName-deduplicated.csv"
if [ "$nMeta" != 0 ]; then
  python3 meta.py --kind deduplicated --period "$period" --csv "$tempDir/tw-rental-data/$targetName-deduplicated.csv" \
    --out $tempDir/tw-rental-data/_meta.json $tempDir/meta/*.json
fi
(cd $tempDir; zip -r "[$targetName][CSV][Deduplicated] TW-Rental-Data.zip" tw-rental-data/)

echo "Result:"
(cd $tempDir; ls -lh *.zip)

mv $tempDir/*.zip .


