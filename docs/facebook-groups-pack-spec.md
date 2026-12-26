# 臉書租屋社團資料集

## 為什麼做

台灣租屋刊登有很大一部分只出現在 Facebook 社團，不在任何租屋平台上。這批刊登的價格、條件與物件型態若不被記錄，民間租屋市場的圖像就缺一塊。本資料集照實收錄社團裡的刊登，不區分刊登者是屋主還是業者，也不與租屋平台的刊登互相去重。

本資料集把固定清單的 Facebook 租屋社團刊登，轉成可長期累積、可重抽欄位、可比對重複刊登的結構化資料，作為開放台灣民間租屋資料的一個來源。原則與其他來源一致：如實記錄，分析和清理交給研究者；公開層只出事實欄位。

## 做什麼

每日產出一個資料包（zip），內含三層 JSONL 與一份 manifest：

- **raw 層**（內部，不公開）：貼文全文與中繼資料。保留原文是為了欄位可重抽、規則可 replay；範本化文字也是紀錄的一部分，不因疑似罐頭文案丟棄。原始貼文與作者僅供內部欄位分析與重複刊登比對，不公開、不做其他利用。
- **samples 層**：結構化欄位，best effort 抽取，判不出填 `null` 不猜測。每列每欄齊全，缺值不整欄缺席。
- **heat 層**：每則貼文在擷取時、次日、第三日的互動快照，用來觀察刊登熱度與下架。
- **manifest.json**：包的自我描述——格式版本、時間窗、每檔列數與 sha256、每團擷取狀態、規則申報。拿到包的人不需要額外文件就能驗證完整性。

公開層以**預覽資料集**出貨（定義見 `schema-1.0-draft.md` §3.8）：獨立於 591 月包、不掛 1.x 版號，欄位與規則仍可能調整，規則改了可以整批重出。首次出貨時間未定。已定的原則：只出事實欄位；刊登者只以雜湊編碼與公司名稱呈現；不公開標題、地址、描述、照片，比照本專案欄位模型。

### 接收端現況（本 repo）

尚未接入 pipeline，仍在逐日驗包與比對的實驗期。已定的方向：

- 公開層的結構化欄位由接收端自 raw 重抽，samples 層作為對照，不直接出貨。
- 一則貼文列出多個房間時拆成一間一列，視為分租；雅房或套房依有無獨立衛浴判定。
- 臉書看不到成交，每則貼文只追蹤三天；觀察期滿以獨立的狀態值標記，不與成交、下架混用。
- raw 層與個資的保存等級比照 591 的原始頁面，只留內部。

### 母體

固定清單的租屋社團，涵蓋雙北與主要都會區。只擷取公開社團，以及擷取者已加入的封閉社團；不加入新社團、不與貼文互動。母體變更（增減社團）視為序列斷點，須在 manifest 申報，趨勢比較不可跨斷點直接比總量。

社團清單是擷取設定的一部分，隨規格版控；每團記錄名稱、區域與隱私預期分級：

| 社團 | 區域 | 分級 |
|---|---|---|
| 大台北租屋網🌞房東盡量PO | 雙北 | open_apply |
| 租屋台北 - Rent House Taipei | 台北 | open_apply |
| 台北租屋、出租專屬社團 | 台北 | public |
| 台北租屋大小事 | 台北 | public |
| 租屋找工作一次到位！大台北工作租屋交流社團 | 雙北 | open_apply |
| 台北/新北租屋【求租、出租】住家/套房/雅房刊登 | 雙北 | open_apply |
| 台北新北租屋之我是好房客！租屋社團 | 雙北 | open_apply |
| 正格租屋快訊（居家住宅） | 全國 | public |
| 大台北好好租屋🪴未看屋前匯款都是詐騙 | 雙北 | public |
| 台中租屋資訊交流，最完整的租屋資訊 | 台中 | public |
| 高雄租屋、出租專屬社團 | 高雄 | public |
| 台南租屋、出租專屬社團 | 台南 | public |
| 新竹租屋好夥伴 | 新竹 | public |

另有 1 個 `screened` 分級的社團（台北），尊重其成員的隱私預期，不在公開文件具名。

排除原則：已沉寂的社團、糾紛討論等非刊登社團不列入。

### 貼文者隱私預期

依社團加入條件分級，不只看公開/私密標籤：

| 分級 | 意義 | 處理 |
|---|---|---|
| `public` | 公開社團 | 事實欄位可進公開資料集 |
| `open_apply` | 封閉但申請即入，多為擋機器人與廣告 | 事實欄位可進公開資料集 |
| `screened` | 有實質審核、明言隱私預期 | 只進內部聚合，`publishable=false`，不逐筆公開 |

理由：私密標籤常只是防機器人，刊登者的實際預期是公開招租；反之，有審核的社團成員預期內容不外流，必須尊重。分級逐團記錄在社團清單中，新增社團先判分級再擷取。

## 怎麼做

### 時間窗

每日固定時間擷取，window 為前一日該時刻至當日該時刻（Asia/Taipei，from 含、to 不含）。raw 只收 `posted_at` 落在 window 內的貼文；執行延遲不移動邊界，連續日的 window 必須相接。審核延遲導致邊界後才出現的貼文併入次一包，並以 manifest 的 `late_posts` 申報筆數與時間範圍，window 不拉長。跳日如實申報。

### 欄位

samples 層欄位分組如下，固定詞彙逐字輸出：

- 識別：`sample_date`、`group_id`、`group_name`、`poster_expectation`、`publishable`、`post_id`、`posted_at`、`permalink`（正規化為數字 group_id 形式，無 query）
- 刊登者：`author_key`（雜湊）、`company_name`、`poster_type_hint`、`author_posts_today`
- 地區：`region_city`、`region_district`（官方全名，對齊本 repo 地區表，縣市與區必須一致）、`region_text`（貼文地點原文）
- 物件：`post_kind`（出租/求租/售屋/其他）、`property_type`（整層住家/獨立套房/分租套房/套房/雅房/車位/店面/辦公/其他；判不出 null、不預設）、`monthly_price_twd`、`price_after_subsidy_twd`、`floor_ping`、`floor`、`total_floor`、`n_bedroom`、`n_living_room`、`n_bathroom`、`n_balcony`（格局欄位僅貼文明確寫出才填）
- 條件：`accepts_rent_subsidy`、`double_subsidy`、`electricity_type`、`electricity_per_kwh`、`water_fee`、`deposit_months`、`deposit_twd`、`allow_pet`、`gender_restriction`、`is_rooftop_addition`、`near_mrt`
- 互動：`n_reactions`、`n_comments_displayed`
- 文字質性（全量）：`style_tags`、`facility_notes`、`space_mentions`、`selling_points`、`red_flags`
- 留言方向：`comment_directions` 分類計數與摘要；留言原文不公開，可讀數與顯示數的落差須註明

raw 層另含 `shared_text` 與 `shared_text_source`：分享貼文被分享的原文，讀到的逐字保留，讀不到 null 並申報來源。

listing 欄位接收端可自行從 raw 重抽；samples 的存在是提供一份當下抽取結果，不是唯一真相。

### 熱度快照

每則貼文三次快照，以包序判定 `snapshot_kind`（`initial`、`+24h`、`+48h`），不以實際年齡判定；`age_hours` 照實填。`(post_id, snapshot_kind)` 在所有包中至多出現一次。`first_pack_date` 記錄貼文首次進 raw 的包。貼文消失標 `closed`，只回報一次，附 `closed_reason`（removed/marked_unavailable/unknown；marked_unavailable 僅貼文明示已租出或已售出時使用）。分享數介面不提供，`n_shares` 恆 null 並在 manifest 申報。

### 照片編碼

照片逐張編碼成本高，採抽樣：互動組（依 reactions＋comments×2 排序取前段）加地區分層隨機對照組，比例與上限寫在 manifest notes。互動組有選擇偏誤，任何統計須註明；隨機組是對照基準。跨團重複刊登只編一次，其餘標 `photo_dup_of`。

編碼為結構化物件：逐張空間分類（固定詞彙）、`space_counts` 由逐張計數衍生（沒拍到的空間為 0 不省略，總和等於總張數）、風格標籤、設備與採光評分及依據。抽樣照片附直接圖片網址供短期人工核對，讀不到為 null；簽名網址會過期，不作長期引用。未抽樣貼文不取圖址。

### 重複刊登

`dup_cluster_id` 以同作者、同價格、同行政區判定同一物件；任一為 null 則不判，寧漏判不誤判。`dup_groups` 與 `dup_post_ids` 只含當天包內出現者；跨日關係事後串接。同一物件跨團刊登在各團是不同 `post_id`。

### 完整性自檢

交付前驗證，不符先修，修不了在 manifest notes 申報並照常交付標記：

- `post_id` 每檔唯一；raw 與 samples 集合相同；heat 的 `initial` 集合等於 raw 集合
- heat 跨包不重複
- manifest 的列數、sha256、每團狀態與檔案一致；所有計數由產出檔案計算
- 某團擷取失敗標 `failed` 仍交付，不與 0 則混淆；平台限流即停止該範圍並記錄，不繞道

時間壓力下的優先序：raw 完整覆蓋與全文，其次 heat 的下架偵測，最後照片編碼與重複判定。

### 格式版本

`manifest.schema_version` 標示格式版本。欄位只加不改名、不刪除；格式變更時版本加一，並在本文件更新現況。歷史由版本控制保存，文件只寫現在的規格。

## 已知限制

- 欄位抽取 best effort，fill rate 不保證；`null` 是判不出，不是沒有。
- 留言可讀數少於顯示數，留言方向為抽樣判讀。
- 照片編碼為抽樣，互動組有選擇偏誤；圖片網址會過期。
- 母體以主要都會區為主，非全國均勻覆蓋；社團增減造成序列斷點。
- 擷取依賴平台介面，限流或介面變更可能造成缺團或缺欄，manifest 會標明。
