#!/bin/bash -e

# change to the directory that contains this script
cd "$(dirname "$0")"

# file path that contains target raw zip files, say, datas/q1/[202501][CSV][Raw] TW-Rental-Data.zip
# the result dedup file will become datas/q1/[202501][CSV][Deduplicated] TW-Rental-Data.zip
rawPath=$1

# exit if rawPath or targetName is not specified
if [ -z "$rawPath" ]; then
  echo "Usage: $0 <sourcePath>"
  exit 1
fi

# convert datas/q1/[202501][CSV][Raw] TW-Rental-Data.zip to 202501
targetName=`basename "$rawPath" | cut -c 2-7`

# unzip files to a temp directory
tempDir=`mktemp -d`

# remove tempDir at the end
trap "rm -rf $tempDir" EXIT

# file in zip may contain space
mkdir $tempDir/raw $tempDir/result $tempDir/tw-rental-data

unzip "$rawPath" -d $tempDir/raw
# move a dir to $tempDir/raw if not existed
if [ ! -d "$tempDir/tw-rental-data/編碼表" ]; then
  mv $tempDir/raw/tw-rental-data/編碼表 $tempDir/tw-rental-data
else
  rm -rf $tempDir/raw/tw-rental-data/編碼表
fi

mv $tempDir/raw/tw-rental-data/*-raw.csv $tempDir/raw

# schema 1.0 起的月包帶 _meta.json：改以「重複物件群組編碼」合併（dedup-<版本>.sql），
# 產物也附 _meta.json；沒有的（0.3）照舊
sql=dedup-single.sql
if [ -f "$tempDir/raw/tw-rental-data/_meta.json" ]; then
  version=$(python3 meta.py --version-of "$tempDir/raw/tw-rental-data/_meta.json")
  sql=dedup-$version.sql
  [ -f "$sql" ] || { echo "!!! 沒有 $sql：不認得資料集版本 $version"; exit 1; }
  ln -s "$(ls $tempDir/raw/*-raw.csv)" $tempDir/dedup-in.csv
fi
cp $sql $tempDir

echo "Merge files... ($sql)"
(cd $tempDir; clickhouse local --queries-file $sql)

ls -l $tempDir/result/deduplicated.csv

mv $tempDir/result/deduplicated.csv "$tempDir/tw-rental-data/$targetName-deduplicated.csv"
if [ $sql != dedup-single.sql ]; then
  python3 meta.py --kind deduplicated --csv "$tempDir/tw-rental-data/$targetName-deduplicated.csv" \
    --out $tempDir/tw-rental-data/_meta.json $tempDir/raw/tw-rental-data/_meta.json
fi
(cd $tempDir; zip -r "[$targetName][CSV][Deduplicated] TW-Rental-Data.zip" tw-rental-data/)

echo "Result:"
(cd $tempDir; ls -lh *.zip)

mv $tempDir/*.zip .


