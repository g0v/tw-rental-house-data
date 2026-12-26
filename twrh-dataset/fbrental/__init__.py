'''臉書租屋社團（fb-rental）：上游每日資料包的收件、驗證、欄位抽取與物件編號。

資料包規格見 docs/facebook-groups-pack-spec.md。上游只給原始貼文；結構化欄位由 extract 用語言模型
自貼文文字抽取，一則貼文可以有多個出租單位（units）。'''
VENDOR = 'fb-rental'
