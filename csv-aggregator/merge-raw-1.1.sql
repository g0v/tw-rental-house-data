-- schema 1.1 的跨月 Raw（季包）：每戶取「物件最後更新時間」最晚的那個月的整列。
-- 與 merge-raw-1.0.sql 的差別：檔裡有臉書租屋社團的列，物件編號是字串、房數等可能有小數，
-- 所以這幾欄的型別寫死；列序仍是 591 的編號照數字由小到大，臉書的列接在後面。
-- 0.3（merge-multiple.sql）是每欄各取跨月常見值，一戶的各欄可能來自不同月份；1.0 的
-- 價格變動次數、在架天數等是累計值，必須整列取最新，季包的一列＝該戶在季末的最後已知狀態。
-- 輸入：raw/*.csv（同一季的月包，必須都是 1.1 欄位表）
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

select * from file('raw/*.csv', CSVWithNames)
-- 同一戶兩個月的更新時間相同時（之後只變了交易狀態，例如隔月下架）取較晚的月份：
-- 檔名 YYYYMM-raw.csv 的字典序就是月份先後。沒有這個排序鍵，取到哪個月不一定。
order by toInt64OrNull("物件編號") asc nulls last, "物件編號" asc, "物件最後更新時間" desc, _file desc
limit 1 by "物件編號"
into outfile 'result/raw.csv'
format CSVWithNames;

select "租屋平台", count(*) "物件數" from file('result/raw.csv', CSVWithNames) group by "租屋平台" format Pretty;
