-- schema 1.0 的跨月 Raw（季包）：每戶取「物件最後更新時間」最晚的那個月的整列。
-- 0.3（merge-multiple.sql）是每欄各取跨月常見值，一戶的各欄可能來自不同月份；1.0 的
-- 價格變動次數、在架天數等是累計值，必須整列取最新，季包的一列＝該戶在季末的最後已知狀態。
-- 輸入：raw/*.csv（同一季的月包，必須都是 1.0 欄位表）
SET format_csv_null_representation = '-';
-- 可重現：單執行緒，「常見值」（anyHeavy）不隨讀檔切塊而變
SET max_threads = 1;
-- 輸出欄沿用來源欄名（「月租金」＝群組內常見值）：運算式裡的名字一律指來源欄，不指別名
SET prefer_column_name_to_alias = 1;
-- 新欄位不靠取樣推型別：稀疏欄（每度電價 2%）與跨月才出現值的欄（刊登時間、照片數）
-- 用前幾萬列推會推錯或兩個月推出不同型別
SET schema_inference_hints = '"刊登平台刊登時間" Nullable(String), "首見月租金" Nullable(Int64), "價格變動次數" Nullable(Int64), "在架天數" Nullable(Int64), "重複物件群組編碼" Nullable(String), "照片數" Nullable(Int64), "電費計價方式" Nullable(Int64), "每度電價" Nullable(Float64), "水費計價方式" Nullable(Int64), "收取服務費？" Nullable(String), "仲介服務費（月數）" Nullable(Float64), "最短租期（月）" Nullable(Float64), "身份要求" Nullable(String), "法定用途" Nullable(Int64), "裝潢程度" Nullable(Int64), "建物面積" Nullable(Float64), "刊登者已驗證？" Nullable(String), "可報稅？" Nullable(String), "可入籍？" Nullable(String), "接受租金補貼？" Nullable(String), "社會住宅？" Nullable(String), "提供家具_桌椅？" Nullable(String), "平台標籤" Nullable(String), "物件網址" Nullable(String), "仲介資訊" Nullable(String), "刊登者編碼" Nullable(String)';

select * from file('raw/*.csv', CSVWithNames)
order by "物件編號" asc, "物件最後更新時間" desc
limit 1 by "物件編號"
into outfile 'result/raw.csv'
format CSVWithNames;

select "租屋平台", count(*) "物件數" from file('result/raw.csv', CSVWithNames) group by "租屋平台" format Pretty;
