<template>
  <div>
    <!-- 版本切換 -->
    <div class="border-y-2 border-ink py-4">
      <p class="text-sm text-ink-soft">選擇資料集版本</p>
      <div class="mt-2 flex flex-wrap gap-2">
        <button
          v-for="item in shownVersions"
          :key="item.id"
          type="button"
          class="border px-4 py-2 text-left"
          :class="
            item.id === version
              ? 'border-ink bg-ink text-paper'
              : 'border-rule bg-transparent hover:border-ink'
          "
          :aria-pressed="item.id === version"
          @click="pick(item.id)"
        >
          <span class="font-mono text-lg font-medium">{{ item.id }}</span>
          <span
            class="ml-2 text-xs"
            :class="item.id === version ? 'text-paper' : 'text-ink-soft'"
            >{{ item.period
            }}{{ item.released > today ? '（尚未發行）' : '' }}</span
          >
        </button>
        <button
          v-if="shownVersions.length < versions.length"
          type="button"
          class="border border-rule px-4 py-2 text-sm hover:border-ink"
          @click="showAll = true"
        >
          顯示全部 {{ versions.length }} 個版本
        </button>
      </div>
      <p class="mt-3 text-sm leading-relaxed">
        <span class="font-mono">{{ version }}</span> 版的原始資料有
        <strong>{{ rawCount }}</strong> 個欄位<template v-if="added.length"
          >，比前一版新增 {{ added.length }} 個</template
        ><template v-if="removed.length"
          >、移除 {{ removed.length }} 個</template
        ><template v-if="deprecatedCount"
          >，其中 {{ deprecatedCount }} 個已停用</template
        >。這一版的其他說明見
        <a
          class="text-tile-deep underline"
          :href="`/about-data-set/${version}`"
          >{{ version }} 版說明</a
        >。
      </p>
    </div>

    <!-- 欄位 -->
    <section
      v-for="group in visibleGroups"
      :key="group.title"
      class="mt-10"
    >
      <h2
        :id="group.title"
        class="border-b-2 border-ink pb-2 font-serif text-2xl font-bold"
      >
        {{ group.title }}
      </h2>
      <p v-if="group.note" class="mt-3 text-sm leading-relaxed text-ink-soft">
        {{ group.note }}
      </p>
      <div
        class="mt-3 hidden border-b border-rule pb-1 text-xs text-ink-soft md:grid md:gap-x-6"
        :class="gridClass"
      >
        <span>欄位</span>
        <span>說明</span>
        <span v-if="hasFacebook">臉書租屋社團的列</span>
      </div>
      <div
        v-for="field in group.fields"
        :key="field.name"
        class="border-b border-rule py-3 md:grid md:gap-x-6"
        :class="gridClass"
      >
        <div>
          <span
            class="font-medium"
            :class="{ 'text-ink-soft line-through': deprecated(field) }"
            >{{ field.name }}</span
          >
          <span class="mt-1 flex flex-wrap gap-1 text-xs">
            <span
              v-if="field.since"
              class="border px-1"
              :class="
                field.since === version
                  ? 'border-tile-deep bg-tile-pale text-tile-deep'
                  : 'border-rule text-ink-soft'
              "
              >{{ field.since }} 新增</span
            >
            <span
              v-if="field.experimental"
              class="border border-rule px-1 text-ink-soft"
              >實驗中</span
            >
            <span
              v-if="deprecated(field)"
              class="border border-rust px-1 text-rust"
              >停用，{{ field.removedIn }} 移除</span
            >
          </span>
        </div>
        <div class="mt-1 text-sm leading-relaxed md:mt-0">
          <template v-if="deprecated(field)">值一律是 <code>-</code>。</template>
          {{ field.desc }}
          <a
            v-if="field.code && codeVisible(field.code)"
            class="text-tile-deep underline"
            :href="`#code-${field.code}`"
            >編碼表</a
          >
          <span v-if="hasFacebook && field.p591" class="mt-1 block"
            >591：{{ field.p591 }}</span
          >
        </div>
        <div
          v-if="hasFacebook"
          class="mt-1 text-sm leading-relaxed md:mt-0"
          :class="{ 'text-ink-soft': !field.fb }"
        >
          <span class="text-xs text-ink-soft md:hidden">臉書：</span
          >{{ field.fb ?? (isDedupGroup(group) ? '同左' : '一律是 -') }}
        </div>
      </div>
    </section>

    <!-- 這一版移除的欄位：留在頁面上，拿舊程式來對的人才找得到 -->
    <section v-if="removed.length" class="mt-10">
      <h2
        id="移除的欄位"
        class="border-b-2 border-ink pb-2 font-serif text-2xl font-bold"
      >
        {{ version }} 版移除的欄位
      </h2>
      <p class="mt-3 text-sm leading-relaxed text-ink-soft">
        以下 {{ removed.length }} 個欄位在 {{ previous }} 版還有、{{
          version
        }}
        版的檔案裡已經沒有。
      </p>
      <div
        v-for="field in removed"
        :key="field.name"
        class="border-b border-rule py-3 md:grid md:grid-cols-[14rem_1fr] md:gap-x-6"
      >
        <div>
          <span class="font-medium text-ink-soft line-through">{{
            field.name
          }}</span>
          <span class="mt-1 flex flex-wrap gap-1 text-xs">
            <span class="border border-rust px-1 text-rust"
              >{{ version }} 移除</span
            >
          </span>
        </div>
        <div class="mt-1 text-sm leading-relaxed text-ink-soft md:mt-0">
          {{ field.desc }}。{{ field.gone ?? '' }}
        </div>
      </div>
    </section>

    <!-- 編碼表 -->
    <section class="mt-12">
      <h2
        id="編碼表"
        class="border-b-2 border-ink pb-2 font-serif text-2xl font-bold"
      >
        編碼表
      </h2>
      <p class="mt-3 text-sm leading-relaxed text-ink-soft">
        編碼表隨每個壓縮檔附在
        <code>tw-rental-data/編碼表/</code>
        目錄下；縣市、鄉鎮市區的編碼較長，請直接看檔案。已發布的編碼只增不改。標「另有不明」的編碼表都有
        <code>65535</code>，代表不明。
      </p>
      <div class="mt-4 grid gap-x-10 gap-y-8 md:grid-cols-2">
        <div
          v-for="table in visibleCodes"
          :id="`code-${table.name}`"
          :key="table.name"
        >
          <h3 class="font-serif text-lg font-bold">
            {{ table.name }}
            <span
              v-if="table.unknown"
              class="ml-1 text-xs font-normal text-ink-soft"
              >另有不明</span
            >
          </h3>
          <table class="mt-1 w-full text-sm">
            <tbody>
              <tr
                v-for="row in table.codes"
                :key="row.code"
                class="border-b border-rule align-top"
              >
                <td class="w-10 py-1 font-mono">{{ row.code }}</td>
                <td class="py-1">
                  {{ row.label }}
                  <span v-if="row.note" class="text-xs text-ink-soft"
                    >（{{ row.note }}）</span
                  >
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import {
  codeTables,
  datasetVersions,
  fieldGroups,
  inVersion,
  isDeprecated,
  latestReleased,
  type DatasetField,
  type FieldGroup
} from '../data/dataset-fields'

const props = defineProps<{
  /** 建置當天的日期（YYYY-MM-DD），決定預設顯示哪一版 */
  today: string
}>()

// 新在前。五個以內全部顯示；六個以上只顯示最新四個，第五個位置是「顯示全部」
const versions = [...datasetVersions].reverse()
const showAll = ref(false)
const shownVersions = computed(() =>
  showAll.value || versions.length <= 5 ? versions : versions.slice(0, 4)
)
const today = ref(props.today)
const version = ref(latestReleased(props.today))

const isDedupGroup = (group: FieldGroup) => group.title.startsWith('消除重複')
const deprecated = (field: DatasetField) => isDeprecated(field, version.value)

const current = computed(
  () => versions.find((item) => item.id === version.value)!
)
const previous = computed(
  () => versions[versions.indexOf(current.value) + 1]?.id
)
const hasFacebook = computed(() => current.value.facebook === true)
const gridClass = computed(() =>
  hasFacebook.value
    ? 'md:grid-cols-[14rem_1fr_15rem]'
    : 'md:grid-cols-[14rem_1fr]'
)

const visibleGroups = computed(() =>
  fieldGroups
    .map((group) => ({
      ...group,
      fields: group.fields.filter((field) => inVersion(field, version.value))
    }))
    .filter((group) => group.fields.length)
)

const rawFields = computed(() =>
  visibleGroups.value
    .filter((group) => !isDedupGroup(group))
    .flatMap((group) => group.fields)
)
const rawCount = computed(() => rawFields.value.length)
const deprecatedCount = computed(
  () => rawFields.value.filter(deprecated).length
)
const added = computed(() =>
  rawFields.value.filter((field) => field.since === version.value)
)
const removed = computed(() => {
  const before = previous.value
  if (!before) return []
  return fieldGroups
    .flatMap((group) => group.fields)
    .filter(
      (field) =>
        inVersion(field, before) && !inVersion(field, version.value)
    )
})

const visibleCodes = computed(() =>
  codeTables
    .filter((table) => inVersion(table, version.value))
    .map((table) => ({
      ...table,
      codes: table.codes.filter((row) => inVersion(row, version.value))
    }))
)
const codeVisible = (name: string) =>
  visibleCodes.value.some((table) => table.name === name)

function pick(id: string) {
  version.value = id
  const url = new URL(window.location.href)
  url.searchParams.set('v', id)
  window.history.replaceState(null, '', url)
}

onMounted(() => {
  today.value = new Date().toLocaleDateString('sv-SE', {
    timeZone: 'Asia/Taipei'
  })
  const asked = new URL(window.location.href).searchParams.get('v')
  version.value =
    asked && versions.some((item) => item.id === asked)
      ? asked
      : latestReleased(today.value)
  // 網址指定的版本被收起來時，直接展開
  if (!shownVersions.value.some((item) => item.id === version.value)) {
    showAll.value = true
  }
})
</script>
