/**
 * 欄位總表的資料（/about-data-set/fields）。
 * 欄位只增不改：新欄位加 since，停用加 deprecatedIn，移除加 removedIn，說明頁就會照版本顯示。
 * dataset-fields.json 的欄位清單與實際檔頭對過帳（1.0、1.1 的原始資料與消除重複資料）。
 */
import groups from './dataset-fields.json'

export interface DatasetField {
  name: string
  desc: string
  /** 哪一版加入；沒寫＝0.3 以前就有 */
  since?: string
  experimental?: boolean
  deprecatedIn?: string
  removedIn?: string
  /** 為什麼停用／移除 */
  gone?: string
  /** 臉書租屋社團的列怎麼填；沒寫＝一律是 - */
  fb?: string
  /** 591 的列特別要說的 */
  p591?: string
  /** 對應的編碼表 */
  code?: string
}

export interface FieldGroup {
  title: string
  note: string
  fields: DatasetField[]
}

export interface DatasetVersion {
  id: string
  released: string
  period: string
  /** 這一版起有臉書租屋社團的列 */
  facebook?: boolean
}

export const fieldGroups = groups as FieldGroup[]

/** 舊在前。0.2 以前的欄位差異見各版說明頁 */
export const datasetVersions: DatasetVersion[] = [
  { id: '0.3', released: '2023-08-31', period: '2023/08 ～ 2026/11' },
  { id: '1.0', released: '2027-01-01', period: '2026/12、2026 年第四季' },
  { id: '1.1', released: '2027-02-01', period: '2027/01 起', facebook: true }
]

export interface CodeTable {
  name: string
  since?: string
  /** 另有 65535＝不明 */
  unknown?: boolean
  codes: { code: number; label: string; since?: string; note?: string }[]
}

const list = (labels: string[]) =>
  labels.map((label, code) => ({ code, label }))

export const codeTables: CodeTable[] = [
  {
    name: '交易狀態',
    unknown: true,
    codes: [
      { code: 0, label: '待出租' },
      { code: 1, label: '已消失', note: '頁面關閉，不確定是否出租' },
      { code: 2, label: '已出租' }
    ]
  },
  {
    name: '刊登者類型',
    unknown: true,
    codes: [
      ...list(['屋主', '代理人', '房仲']),
      {
        code: 3,
        label: '房客',
        since: '1.1',
        note: '原房客找人接手或分租；目前只有臉書的列使用'
      }
    ]
  },
  {
    name: '建物類型',
    unknown: true,
    codes: list([
      '公寓',
      '透天',
      '電梯大樓',
      '華廈',
      '工商業大樓',
      '倉庫',
      '店面（店鋪）',
      '廠辦',
      '工廠',
      '農舍'
    ])
  },
  {
    name: '物件類型',
    unknown: true,
    codes: [
      ...list([
        '整層住家',
        '獨立套房',
        '分租套房',
        '雅房',
        '車位',
        '其他',
        '倉庫',
        '場地',
        '攤位'
      ]),
      {
        code: 9,
        label: '套房',
        since: '1.1',
        note: '只寫套房，沒說是獨立或分租；目前只有臉書的列使用'
      }
    ]
  },
  {
    name: '押金類型',
    unknown: true,
    codes: [
      ...list(['月', '定額', '面議', '其他']),
      { code: 4, label: '免押金', since: '1.1', note: '刊登寫明不收押金；1.0 以前歸在「其他」' }
    ]
  },
  { name: '性別限制', unknown: true, codes: list(['不限', '限女', '限男', '其他']) },
  {
    name: '電費計價方式',
    since: '1.0',
    codes: list(['未填', '依台電帳單', '平分帳單', '刊登者自訂'])
  },
  {
    name: '水費計價方式',
    since: '1.0',
    codes: list(['未填', '依台水帳單', '平分帳單', '刊登者自訂'])
  },
  {
    name: '裝潢程度',
    since: '1.0',
    codes: list(['未填', '尚未裝潢', '簡易裝潢', '中檔裝潢', '高檔裝潢'])
  },
  {
    name: '法定用途',
    since: '1.0',
    codes: [
      { code: 0, label: '未填' },
      ...[
        ['住家用', 'A'],
        ['商業用', 'B'],
        ['工業用', 'C'],
        ['農業用', 'D'],
        ['農舍', 'E'],
        ['住商用', 'F'],
        ['住工用', 'G'],
        ['工商用', 'H'],
        ['共有部分', 'J'],
        ['列管標準廠房', 'K'],
        ['國民住宅', 'L'],
        ['市場攤位', 'M'],
        ['停車空間', 'P'],
        ['其他', 'T'],
        ['見使用執照', 'Y'],
        ['見其他登記事項', 'Z']
      ].map(([label, letter], index) => ({
        code: index + 1,
        label: label!,
        note: `地政司代碼 ${letter}`
      }))
    ]
  }
]

const num = (version: string | undefined, fallback: number) =>
  version === undefined ? fallback : Number(version)

/** 這個欄位在 version 版的檔案裡嗎 */
export function inVersion(
  item: { since?: string; removedIn?: string },
  version: string
): boolean {
  const v = Number(version)
  return num(item.since, 0) <= v && v < num(item.removedIn, Infinity)
}

export function isDeprecated(field: DatasetField, version: string): boolean {
  return (
    field.deprecatedIn !== undefined &&
    Number(field.deprecatedIn) <= Number(version)
  )
}

/** 已發行的最新版（說明頁可以比第一份資料早上線） */
export function latestReleased(today: string): string {
  const released = datasetVersions.filter((v) => v.released <= today)
  return (released[released.length - 1] ?? datasetVersions[0]!).id
}
