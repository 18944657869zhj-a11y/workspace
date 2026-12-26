<script setup>
import { computed, ref } from 'vue'
import {
  store, MEAL_LABEL, MEAL_TIME, MEAL_ICON, NUTRIENT_ROWS, openOverlay, applyPlan,
} from '../../store'

const today = new Date().toLocaleDateString('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' })
// 入口 feature key → overlay key：原版 FEATURE_OPEN 中 'cooking' 映射到 overlay-cook
const FEATURE_MAP = { fridge: 'fridge', eat: 'eat', cooking: 'cook', label: 'label', box: 'box' }
const openFeature = (key) => openOverlay(FEATURE_MAP[key] || key, 'main')

const s = computed(() => store.summary)
const actual = computed(() => s.value.actual || {})
const achievement = computed(() => s.value.achievement || {})
// 营养明细：指标口径与档案页、周记共用 NUTRIENT_ROWS
const nRows = computed(() =>
  NUTRIENT_ROWS.map(({ key, label, unit }) => {
    const got = actual.value[key] || 0
    const need = s.value.target?.[key] || 0
    const pct = Math.min(100, achievement.value[key] || 0)
    return { key, label, unit, got, need, pct }
  })
)
const NUTRIENT_COLOR = {
  protein_g: 'var(--c-protein)',
  fat_g: 'var(--c-fat)',
  carbs_g: 'var(--c-carbs)',
  fiber_g: 'var(--c-fiber)',
}
// 四层圆环：外→内对应蛋白质 / 脂肪 / 碳水 / 膳食纤维；热量只走中间数字
const RING_R = [66, 55, 44, 33]
const rings = computed(() =>
  nRows.value.filter((n) => n.key !== 'calories').map((n, i) => {
    const radius = RING_R[i]
    const circ = 2 * Math.PI * radius
    return { ...n, radius, circ, color: NUTRIENT_COLOR[n.key], dash: `${(n.pct / 100) * circ} ${circ}` }
  })
)
const kcalGot = computed(() => Math.round(actual.value.calories || 0))
const kcalNeed = computed(() => Math.round(s.value.target?.calories || 0))
const focusKey = ref('')
const toggleFocus = (key) => { focusKey.value = focusKey.value === key ? '' : key }

// 三餐 · 日记：真实记录优先（吃了什么以用户记录为准），没有记录才回落到方案里的食材
const mealCards = computed(() =>
  ['breakfast', 'lunch', 'dinner', 'snack'].map((type) => {
    const items = store.meals.filter((m) => m.meal_type === type).flatMap((m) => m.items || [])
    const plan = store.appliedPlan?.meals?.[type]
    if (items.length) {
      return {
        type, source: 'record', count: items.length, dishes: [],
        kcal: Math.round(items.reduce((sum, it) => sum + (it.calories || 0), 0)),
        tags: [...new Set(items.map((it) => it.name))],
      }
    }
    const tags = plan?.ingredients || []
    return { type, source: tags.length ? 'plan' : 'none', count: 0, kcal: 0, tags, dishes: plan?.dishes || [] }
  })
)
const mealLabel = (m) => {
  if (m.source === 'record') return `已录：${m.kcal} kcal · ${m.count} 项`
  if (m.source === 'plan') return '今日方案（点标签可删改 · 实际记录优先）'
  return '今日方案：'
}
const streak = computed(() => store.meals.length)

// 点开某个餐次的方案标签：查看用了哪些食材，删掉不想吃的
const sheetType = ref('')
const sheet = computed(() => store.appliedPlan?.meals?.[sheetType.value] || null)
const closeSheet = () => { sheetType.value = '' }
const delTag = (name) => {
  applyPlan(sheetType.value, sheet.value.dishes, sheet.value.ingredients.filter((n) => n !== name))
  if (!sheet.value) closeSheet()
}
const clearMeal = () => {
  applyPlan(sheetType.value, [], [])
  closeSheet()
}
</script>

<template>
  <!-- 顶部品牌区 + 快捷入口 -->
  <div class="hero">
    <header class="home-header">
      <div class="user">
        <div class="avatar">🥝</div>
        <div class="meta">
          <div class="nickname">老板</div>
          <div class="date">{{ today }}</div>
        </div>
      </div>
      <div class="meal-ticket">饭票 <b>12</b></div>
    </header>
    <div class="quick-entries">
      <div class="qe" @click="openFeature('fridge')"><img src="/assets/wx/entries/fridge.png" alt=""><span>冰箱管家</span></div>
      <div class="qe" @click="openFeature('eat')"><img src="/assets/wx/entries/recommend.png" alt=""><span>吃什么呢</span></div>
      <div class="qe" @click="openFeature('cooking')"><img src="/assets/wx/entries/cooking-flow.png" alt=""><span>烹饪助手</span></div>
      <div class="qe" @click="openFeature('label')"><img src="/assets/wx/entries/ingredient.png" alt=""><span>配料/进口</span></div>
      <div class="qe" @click="openFeature('box')"><img src="/assets/wx/entries/blank.png" alt=""><span>抽卡盲盒</span></div>
    </div>
  </div>

  <div class="body">
    <!-- 今日营养目标 -->
    <section class="card goal-card">
      <div class="goal-layout">
        <div class="rings" :class="{ dim: focusKey && focusKey !== 'calories' }">
          <svg viewBox="0 0 148 148" aria-hidden="true">
            <circle
              v-for="r in rings"
              :key="r.key + '-bg'"
              cx="74"
              cy="74"
              :r="r.radius"
              class="ring-bg"
              :stroke="r.color"
            />
            <circle
              v-for="r in rings"
              v-show="r.pct > 0"
              :key="r.key"
              cx="74"
              cy="74"
              :r="r.radius"
              class="ring-fg"
              :class="{ on: !focusKey || focusKey === r.key }"
              :stroke="r.color"
              :stroke-dasharray="r.dash"
            />
          </svg>
          <span :class="{ on: !focusKey || focusKey === 'calories' }">
            <b>{{ kcalGot }}</b>
            <i>/{{ kcalNeed }}</i>
            <em>kcal</em>
          </span>
        </div>
        <div class="n-bars">
          <button
            type="button"
            class="n-bar"
            v-for="n in nRows"
            :key="n.key"
            :data-n="n.key"
            :class="{ on: focusKey === n.key }"
            @click="toggleFocus(n.key)"
          >
            <i class="n-dot"></i>
            <span class="n-name">{{ n.label }}</span>
            <span class="n-num">{{ n.got }}<em>/{{ n.need }}{{ n.unit }}</em></span>
            <span class="n-bar-track"><i :style="{ width: n.pct + '%' }"></i></span>
          </button>
        </div>
      </div>
    </section>

    <!-- 三餐 · 日记 -->
    <section class="diary-section">
      <div class="diary-head"><span class="diary-badge">Dairy</span><h3>三餐 · 日记</h3></div>
      <div class="kiwi-tip">🥝 你已累计记录 <b>{{ streak }}</b> 天，为一个更健康的你喝彩！</div>
      <div>
        <div class="meal-card" v-for="m in mealCards" :key="m.type">
          <div class="m-title">{{ MEAL_ICON[m.type] }} {{ MEAL_LABEL[m.type] }}</div>
          <div class="m-time">推荐时段：{{ MEAL_TIME[m.type] }}</div>
          <div class="m-label">{{ mealLabel(m) }}</div>
          <div class="m-tags" :class="{ clickable: m.source === 'plan' }" @click="m.source === 'plan' && (sheetType = m.type)">
            <span class="m-tag" v-for="(n, i) in m.tags" :key="i">{{ n }}</span>
            <span class="m-tag-empty" v-if="!m.tags.length">还没有记录，去「吃什么呢」生成一套方案</span>
          </div>
          <button class="m-add" @click="openOverlay('meal', m.type)">+</button>
        </div>
      </div>
    </section>
  </div>

  <!-- 方案食材：查看 / 删改 / 取消采用 -->
  <div class="mf-mask" v-if="sheetType" @click.self="closeSheet">
    <div class="mf-sheet">
      <div class="mf-sheet-head">
        <span>{{ MEAL_ICON[sheetType] }} {{ MEAL_LABEL[sheetType] }} · 方案食材</span>
        <span class="mf-close" @click="closeSheet">✕</span>
      </div>
      <div class="rr-note" v-if="sheet?.dishes?.length">菜名：{{ sheet.dishes.join('、') }}</div>
      <div class="rr-ing">
        <span class="rr-chip" v-for="n in sheet?.ingredients || []" :key="n">{{ n }}<i class="rr-chip-del" @click="delTag(n)">✕</i></span>
      </div>
      <div class="mf-tip">这些只是方案预填的食材建议，点了才删。真实吃了什么，以你拍照或手填记下的那一餐为准。</div>
      <div class="mf-sheet-actions">
        <button class="btn btn-dark half" @click="clearMeal">取消采用</button>
        <button class="btn btn-primary half" @click="closeSheet">完成</button>
      </div>
    </div>
  </div>
</template>
