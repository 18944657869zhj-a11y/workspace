<script setup>
import { computed, ref, watch } from 'vue'
import { getShiyun } from '../../api'

const WDS = ['日', '一', '二', '三', '四', '五', '六']
const FIELDS = [
  ['时代', '时代'],
  ['出处', '出处'],
  ['原料', '原料'],
  ['做法', '做法'],
  ['原文', '原文'],
]
const today = new Date()
today.setHours(0, 0, 0, 0)

const selected = ref(new Date(today))
const cursor = ref(new Date(today.getFullYear(), today.getMonth(), 1))
const monthOpen = ref(false)
const recipe = ref(null)
const error = ref('')

const sameDay = (a, b) => a.toDateString() === b.toDateString()
const startOfWeek = (d) => {
  const x = new Date(d)
  x.setDate(d.getDate() - d.getDay())
  return x
}

const title = computed(() => `${cursor.value.getFullYear()}年${cursor.value.getMonth() + 1}月`)

const week = computed(() => {
  const start = startOfWeek(selected.value)
  return WDS.map((wd, i) => {
    const d = new Date(start)
    d.setDate(start.getDate() + i)
    return { wd, num: d.getDate(), date: d, selected: sameDay(d, selected.value), today: sameDay(d, today) }
  })
})

const monthCells = computed(() => {
  const y = cursor.value.getFullYear()
  const m = cursor.value.getMonth()
  const first = new Date(y, m, 1)
  const days = new Date(y, m + 1, 0).getDate()
  const cells = Array.from({ length: first.getDay() }, () => null)
  for (let n = 1; n <= days; n++) {
    const d = new Date(y, m, n)
    cells.push({ num: n, date: d, selected: sameDay(d, selected.value), today: sameDay(d, today) })
  }
  return cells
})

const pick = (d) => {
  if (!d) return
  selected.value = new Date(d)
  cursor.value = new Date(d.getFullYear(), d.getMonth(), 1)
}

const shiftMonth = (delta) => {
  cursor.value = new Date(cursor.value.getFullYear(), cursor.value.getMonth() + delta, 1)
}

const ymd = computed(() => {
  const d = selected.value
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
})

const dateText = computed(() => `${ymd.value} 星期${WDS[selected.value.getDay()]}`)

const lunarText = computed(() => {
  const d = selected.value
  try {
    const lunar = new Intl.DateTimeFormat('zh-CN-u-ca-chinese', { month: 'long', day: 'numeric' }).format(d)
    return `${d.getFullYear()}.${d.getMonth() + 1}.${d.getDate()} 农历${lunar}`
  } catch {
    return `${d.getFullYear()}.${d.getMonth() + 1}.${d.getDate()}`
  }
})

watch(ymd, async (day) => {
  error.value = ''
  const d = await getShiyun(day)
  if (d?.code === 0) recipe.value = d.data
  else {
    recipe.value = null
    error.value = d?.message || '食韵暂不可用'
  }
}, { immediate: true })
</script>

<template>
  <div class="hero hero-tall">
    <div class="hero-back">🏠</div>
    <div class="week-cal">
      <button type="button" class="cal-title" @click="monthOpen = !monthOpen">{{ title }} ▾</button>
      <div class="cal-nav" v-if="monthOpen">
        <button type="button" @click="shiftMonth(-1)">‹</button>
        <button type="button" @click="pick(today)">今天</button>
        <button type="button" @click="shiftMonth(1)">›</button>
      </div>
      <div class="cal-days" v-if="!monthOpen">
        <div
          class="cal-day"
          :class="{ selected: d.selected, today: d.today }"
          v-for="d in week"
          :key="d.date.toISOString()"
          @click="pick(d.date)"
        >
          <span class="wd">{{ d.wd }}</span><span class="num">{{ d.num }}</span>
        </div>
      </div>
      <div class="cal-month" v-else>
        <span class="cal-wd" v-for="wd in WDS" :key="wd">{{ wd }}</span>
        <button
          type="button"
          class="cal-cell"
          :class="{ selected: c?.selected, today: c?.today, empty: !c }"
          v-for="(c, i) in monthCells"
          :key="i"
          :disabled="!c"
          @click="pick(c?.date)"
        >{{ c?.num || '' }}</button>
      </div>
    </div>
  </div>
  <div class="body">
    <section class="card">
      <div class="shiyun-date">{{ dateText }}</div>
      <div class="shiyun-art">🍵</div>
      <div class="shiyun-lunar">{{ lunarText }}</div>
      <div class="shiyun-quote" v-if="recipe">是日食韵：{{ recipe.菜名 }}</div>
      <div class="shiyun-quote" v-else-if="error">{{ error }}</div>
      <div class="shiyun-quote" v-else>正在取今日食韵…</div>
      <dl class="shiyun-fields" v-if="recipe">
        <div class="shiyun-field" v-for="[key, label] in FIELDS" :key="key">
          <dt>{{ label }}</dt>
          <dd>{{ recipe[key] }}</dd>
        </div>
      </dl>
    </section>
  </div>
</template>
