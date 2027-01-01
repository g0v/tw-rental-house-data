-- schema 1.1 的 Deduplicated（docs/schema-1.0-draft.md §3.7、§3.11）：以「重複物件群組編碼」合併。
-- 與 dedup-1.0.sql 的差別：1.0 停用的 14 欄已移除、多了貼文內編號／整層格局／路名三欄、
-- 同一份檔裡有臉書租屋社團的列（物件編號是字串、沒有建築類型與座標）。
-- 591 的鍵：縣市、鄉鎮市區、物件類型、建築類型、樓層、樓高、坪數、格局、約略座標都相同；
-- 沒有鍵的列（缺座標或坪數）各自一列。臉書的鍵由匯出端算好（同刊登者、同行政區、同路名的
-- 同一個房號；缺房號或路名時是同一段文字裡的同一個單位），兩個平台的鍵不會相同，不會互併。
-- 月租金不在鍵裡：同一物件由不同刊登者以不同價格刊登是常態——「月租金」出常見值，
-- 另出最低／最高；其餘欄位出群組內的常見值，計數類取最大。
-- 輸入：dedup-in.csv（單月＝月包的 raw csv；跨月＝merge-raw-1.0.sql 的結果）
-- 同一個刊登者、條件相同但租金不同的，當成不同間（2027-01-01 晚拍板）：同一群裡同一位刊登者
-- 曾經同時在架、租金不同的刊登（同棟同層同坪的不同房間），他在這一群的刊登按租金分開，
-- 各成一列；「重複物件群組編碼」欄仍出原編碼，所以拆開的幾列編碼相同。不同刊登者開價不同
-- （屋主與仲介）、先後刊登價格不同（降價重刊）、同價重複刊登，都照舊合併。
-- 12 月實測：1,115 群受影響、多 1,486 列；照片驗證見 docs/schema-1.0-draft.md §3.7。
SET format_csv_null_representation = '-';
-- 可重現：單執行緒，「常見值」（anyHeavy）不隨讀檔切塊而變
SET max_threads = 1;
-- 年度包（十二個月）的排序與分組放不進 publisher task 的 4 GB：超過 1 GB 就溢寫到磁碟
SET max_bytes_before_external_sort = 1000000000;
SET max_bytes_before_external_group_by = 1000000000;
-- 輸出欄沿用來源欄名（「月租金」＝群組內常見值）：運算式裡的名字一律指來源欄，不指別名
SET prefer_column_name_to_alias = 1;
-- 新欄位不靠取樣推型別：稀疏欄（每度電價 2%）與跨月才出現值的欄（刊登時間、照片數）
-- 用前幾萬列推會推錯或兩個月推出不同型別
SET schema_inference_hints = '"刊登平台刊登時間" Nullable(String), "首見月租金" Nullable(Int64), "價格變動次數" Nullable(Int64), "在架天數" Nullable(Int64), "重複物件群組編碼" Nullable(String), "照片數" Nullable(Int64), "電費計價方式" Nullable(Int64), "每度電價" Nullable(Float64), "水費計價方式" Nullable(Int64), "收取服務費？" Nullable(String), "仲介服務費（月數）" Nullable(Float64), "最短租期（月）" Nullable(Float64), "身份要求" Nullable(String), "法定用途" Nullable(Int64), "裝潢程度" Nullable(Int64), "建物面積" Nullable(Float64), "可報稅？" Nullable(String), "可入籍？" Nullable(String), "接受租金補貼？" Nullable(String), "社會住宅？" Nullable(String), "平台標籤" Nullable(String), "物件網址" Nullable(String), "仲介資訊" Nullable(String), "刊登者編碼" Nullable(String), "物件編號" Nullable(String), "衛浴數" Nullable(Float64), "房數" Nullable(Float64), "客廳數" Nullable(Float64), "押金月數" Nullable(Float64), "坪數" Nullable(Float64), "每坪租金（含管理費與停車費）" Nullable(Float64), "格局編碼（陽台/衛浴/房/廳）" Nullable(String), "貼文內編號" Nullable(String), "整層格局" Nullable(String), "路名" Nullable(String), "疑似重刊自" Nullable(String), "重刊次數" Nullable(Int64), "重刊間隔天數" Nullable(Int64)';

-- 先把要拆的（群組編碼, 刊登者）另存一份，主查詢照原樣讀檔：兩段分開，主查詢的讀檔順序與
-- 記憶體用量不受影響（anyHeavy 的常見值看順序，季包會溢寫磁碟）
with residential as (
  select "重複物件群組編碼", "刊登者編碼", "月租金", "租屋平台", "物件首次發現時間", "物件最後更新時間"
  from file('dedup-in.csv', CSVWithNames)
  where ("租屋平台" != '臉書租屋社團' and "建築類型" in (0, 1, 2) and "物件類型" in (0, 1, 2, 3, 4) and "建物樓高" < 90
  and "所在樓層" < 90 and "坪數" < 500 and "每坪租金（含管理費與停車費）" < 15000)
-- 臉書的列：貼文多半不寫建築類型、樓高、坪數，沒寫的不當成不合格；物件類型多收 9（套房）
-- 與 65535（貼文沒寫、判不出類型的出租單位，約一成五），只排除 5（店面、辦公等）
or ("租屋平台" = '臉書租屋社團' and "物件類型" in (0, 1, 2, 3, 4, 9, 65535) and ifNull("建物樓高", 0) < 90
  and ifNull("所在樓層", 0) < 90 and ifNull("坪數", 0) < 500 and ifNull("每坪租金（含管理費與停車費）", 0) < 15000)
)
  select distinct a."重複物件群組編碼", a."刊登者編碼"
  from residential a inner join residential b
    on a."重複物件群組編碼" = b."重複物件群組編碼" and a."刊登者編碼" = b."刊登者編碼"
  where a."月租金" != b."月租金" and a."租屋平台" != '臉書租屋社團'
    -- 同時在架＝在架期間至少重疊一整天；前一則下架當天接著重刊的不算
    and substring(toString(a."物件首次發現時間"), 1, 10) < substring(toString(b."物件最後更新時間"), 1, 10)
    and substring(toString(b."物件首次發現時間"), 1, 10) < substring(toString(a."物件最後更新時間"), 1, 10)
into outfile 'result/split-listers.csv' format CSVWithNames;

select
any("重複物件群組編碼") "重複物件群組編碼",
count("物件編號") "重複物件數",
-- 591 的編號是數字、照數字比大小（同 1.0）；臉書的是「貼文編號-貼文內編號」、照字串比
coalesce(toString(max(toInt64OrNull("物件編號"))), max("物件編號")) "最大物件編號",
coalesce(toString(min(toInt64OrNull("物件編號"))), min("物件編號")) "最小物件編號",
max("物件首次發現時間") "最大物件首次發現時間",
min("物件首次發現時間") "最小物件首次發現時間",
max("物件最後更新時間") "物件最後更新時間",
anyHeavy("租屋平台") "租屋平台",
anyHeavy("縣市") "縣市",
anyHeavy("鄉鎮市區") "鄉鎮市區",
anyHeavy("約略地點_x") "常見約略地點_x",
anyHeavy("約略地點_y") "常見約略地點_y",
max("房屋出租狀態") "房屋曾出租過",
max("出租大約時間") "最後出租時間",
max("出租所費天數") "最大出租所費天數",
anyHeavy("月租金") "月租金",
min("月租金") "最低月租金",
max("月租金") "最高月租金",
anyHeavy("押金類型") "押金類型",
anyHeavy("押金月數") "押金月數",
anyHeavy("押金金額") "押金金額",
anyHeavy("需要管理費？") "需要管理費？",
anyHeavy("月管理費") "月管理費",
anyHeavy("提供車位？") "提供車位？",
anyHeavy("需要停車費？") "需要停車費？",
anyHeavy("月停車費") "月停車費",
anyHeavy("每坪租金（含管理費與停車費）") "每坪租金（含管理費與停車費）",
anyHeavy("建築類型") "建築類型",
anyHeavy("物件類型") "物件類型",
anyHeavy("自報頂加？") "自報頂加？",
anyHeavy("所在樓層") "所在樓層",
anyHeavy("建物樓高") "建物樓高",
anyHeavy("距頂樓層數") "距頂樓層數",
anyHeavy("坪數") "坪數",
anyHeavy("陽台數") "陽台數",
anyHeavy("衛浴數") "衛浴數",
anyHeavy("房數") "房數",
anyHeavy("客廳數") "客廳數",
anyHeavy("格局編碼（陽台/衛浴/房/廳）") "格局編碼（陽台/衛浴/房/廳）",
anyHeavy("額外費用_電費？") "額外費用_電費？",
anyHeavy("額外費用_水費？") "額外費用_水費？",
anyHeavy("額外費用_瓦斯？") "額外費用_瓦斯？",
anyHeavy("額外費用_網路？") "額外費用_網路？",
anyHeavy("額外費用_第四台？") "額外費用_第四台？",
anyHeavy("有身份限制？") "有身份限制？",
anyHeavy("有性別限制？") "有性別限制？",
anyHeavy("性別限制") "性別限制",
anyHeavy("可炊？") "可炊？",
anyHeavy("可寵？") "可寵？",
anyHeavy("有產權登記？") "有產權登記？",
anyHeavy("刊登者類型") "刊登者類型",
anyHeavy("刊登者編碼") "常見刊登者編碼",
uniqExact("刊登者編碼") "刊登者數",
anyHeavy("仲介資訊") "仲介資訊",
anyHeavy("提供家具_床？") "提供家具_床？",
anyHeavy("提供家具_電視？") "提供家具_電視？",
anyHeavy("提供家具_熱水器？") "提供家具_熱水器？",
anyHeavy("提供家具_冷氣？") "提供家具_冷氣？",
anyHeavy("提供家具_沙發？") "提供家具_沙發？",
anyHeavy("提供家具_洗衣機？") "提供家具_洗衣機？",
anyHeavy("提供家具_衣櫃？") "提供家具_衣櫃？",
anyHeavy("提供家具_冰箱？") "提供家具_冰箱？",
anyHeavy("提供家具_網路？") "提供家具_網路？",
anyHeavy("提供家具_第四台？") "提供家具_第四台？",
anyHeavy("提供家具_天然瓦斯？") "提供家具_天然瓦斯？",
min("刊登平台刊登時間") "最早刊登平台刊登時間",
argMin("首見月租金", "物件首次發現時間") "首見月租金",
max("價格變動次數") "最大價格變動次數",
max("在架天數") "最大在架天數",
max("照片數") "最大照片數",
anyHeavy("電費計價方式") "電費計價方式",
anyHeavy("每度電價") "每度電價",
anyHeavy("水費計價方式") "水費計價方式",
anyHeavy("收取服務費？") "收取服務費？",
anyHeavy("仲介服務費（月數）") "仲介服務費（月數）",
anyHeavy("最短租期（月）") "最短租期（月）",
anyHeavy("身份要求") "身份要求",
anyHeavy("法定用途") "法定用途",
anyHeavy("裝潢程度") "裝潢程度",
anyHeavy("建物面積") "建物面積",
anyHeavy("可報稅？") "可報稅？",
anyHeavy("可入籍？") "可入籍？",
anyHeavy("接受租金補貼？") "接受租金補貼？",
anyHeavy("社會住宅？") "社會住宅？",
anyHeavy("平台標籤") "平台標籤",
anyHeavy("貼文內編號") "貼文內編號",
anyHeavy("整層格局") "整層格局",
anyHeavy("路名") "路名",
max("重刊次數") "最大重刊次數"
from file('dedup-in.csv', CSVWithNames)
where ("租屋平台" != '臉書租屋社團' and "建築類型" in (0, 1, 2) and "物件類型" in (0, 1, 2, 3, 4) and "建物樓高" < 90
  and "所在樓層" < 90 and "坪數" < 500 and "每坪租金（含管理費與停車費）" < 15000)
-- 臉書的列：貼文多半不寫建築類型、樓高、坪數，沒寫的不當成不合格；物件類型多收 9（套房）
-- 與 65535（貼文沒寫、判不出類型的出租單位，約一成五），只排除 5（店面、辦公等）
or ("租屋平台" = '臉書租屋社團' and "物件類型" in (0, 1, 2, 3, 4, 9, 65535) and ifNull("建物樓高", 0) < 90
  and ifNull("所在樓層", 0) < 90 and ifNull("坪數", 0) < 500 and ifNull("每坪租金（含管理費與停車費）", 0) < 15000)
group by multiIf(
  "重複物件群組編碼" is null, concat('id:', "物件編號"),
  ("重複物件群組編碼", "刊登者編碼") in (
    select "重複物件群組編碼", "刊登者編碼" from file('result/split-listers.csv', CSVWithNames,
      '"重複物件群組編碼" Nullable(String), "刊登者編碼" Nullable(String)')),
    concat("重複物件群組編碼", '|', "刊登者編碼", '|', toString("月租金")),
  "重複物件群組編碼")
order by "重複物件數" desc, max(toInt64OrNull("物件編號")) desc nulls last, "最大物件編號" desc
into outfile 'result/deduplicated.csv' format CSVWithNames;

select "租屋平台", count(*) "群組數", sum("重複物件數") "物件數" from file('result/deduplicated.csv', CSVWithNames) group by "租屋平台" format Pretty;
