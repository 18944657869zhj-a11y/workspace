<script setup>
import { computed, ref } from 'vue'
import { store, CAT_TARGET, MEAL_LABEL, MEAL_TIME, MEAL_ICON, openOverlay } from '../../store'
import { loadAdvice } from '../../api'

const today = new Date().toLocaleDateString('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' })
// 入口 feature key → overlay key：原版 FEATURE_OPEN 中 'cooking' 映射到 overlay-cook
const FEATURE_MAP = { fridge: 'fridge', eat: 'eat', cooking: 'cook', label: 'label', box: 'box' }
const openFeature = (key) => openOverlay(FEATURE_MAP[key] || key, 'main')

const s = computed(() => store.summary)
const actual = computed(() => s.value.actual || {})
const achievement = computed(() => s.value.achievement || {})
const variety = computed(() => s.value.ingredient_variety || { current: 0, target: 12 })

const balancePct = computed(() => (s.value.balance_score ?? 0) * 10 + '%')
const happyPct = computed(() => (s.value.happiness_index ?? 0) * 10 + '%')
const varietyRing = computed(() => {
  const pct = variety.value.target ? variety.value.current / variety.value.target : 0
  return `conic-gradient(var(--brand) ${pct * 360}deg, #eee 0deg)`
})

const catCount = computed(() => {
  const c = { 谷薯: 0, 蔬果: 0, 肉蛋: 0, 其他: 0 }
  store.meals.forEach((m) =>
    (m.items || []).forEach((it) => { if (c[it.category] !== undefined) c[it.category] += 1 })
  )
  return c
})
const goalRows = [
  { cat: '谷薯', name: '🌾 谷薯' },
  { cat: '蔬果', name: '🥬 蔬果' },
  { cat: '肉蛋', name: '🥩 肉蛋' },
  { cat: '其他', name: '🥛 其他' },
]
// 营养明细行：标签 / 字段 / 单位
const NUTRIENTS = [
  ['蛋白质', 'protein_g', 'g'], ['膳食纤维', 'fiber_g', 'g'], ['碳水化合物', 'carbs_g', 'g'],
  ['脂肪', 'fat_g', 'g'], ['热量', 'calories', 'kcal'],
]
const nRows = computed(() =>
  NUTRIENTS.map(([label, key, unit]) => ({
    label,
    val: `${actual.value[key] || 0}${unit}`,
    pct: `${achievement.value[key] || 0}%`,
  }))
)

const defaultTags = ['小米粥', '茶叶蛋', '清炒白菜']
const mealCards = computed(() =>
  ['breakfast', 'lunch', 'dinner', 'snack'].map((type) => {
    const meals = store.meals.filter((m) => m.meal_type === type)
    const items = meals.flatMap((m) => m.items || [])
    const kcal = items.reduce((sum, it) => sum + (it.calories || 0), 0)
    const names = items.map((it) => it.name).slice(0, 4)
    return { type, items: items.length, kcal, names, hasItems: items.length > 0 }
  })
)
const streak = computed(() => store.meals.length)

const exExpanded = ref(false)
const exNames = ['维生素A', '维生素B1', '维生素B2', '钙', '铁', '锌', '镁', '钾', '膳食纤维']

// 今日建议：只在用户点按钮时生成，进页面/刷新都不自动调（一次生成 2~10s，别让首页白等）
const advLoading = ref(false)
const advice = ref('')
const advSources = ref([])
const advOffline = ref('')

const refreshAdvice = async () => {
  if (advLoading.value) return
  advLoading.value = true
  advOffline.value = ''
  const data = await loadAdvice()
  advLoading.value = false
  if (data?.offline) {
    advOffline.value = data.message
    return
  }
  advice.value = data.advice || ''
  advSources.value = data.sources || []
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
    <!-- 指标卡 -->
    <section class="indices">
      <div class="index-card balance">
        <div class="index-label">均衡指数</div>
        <div class="index-value"><b>{{ s.balance_score ?? 0 }}</b>/10</div>
        <div class="progress"><span :style="{ width: balancePct }"></span></div>
      </div>
      <div class="index-card happy">
        <div class="index-label">快乐指数</div>
        <div class="index-value"><b>{{ s.happiness_index ?? 0 }}</b>/10</div>
        <div class="progress"><span :style="{ width: happyPct }"></span></div>
      </div>
    </section>

    <!-- 每日小目标：12 种食材 -->
    <section class="card goal-card">
      <div class="card-title">每日小目标：12种食材</div>
      <div class="goal-layout">
        <div class="ring" :style="{ background: varietyRing }"><span>{{ variety.current }}/{{ variety.target }}</span></div>
        <div class="goal-list">
          <div class="goal-row" v-for="r in goalRows" :key="r.cat">
            <span class="g-name">{{ r.name }}</span>
            <span class="g-count">{{ Math.min(catCount[r.cat], CAT_TARGET[r.cat]) }}/{{ CAT_TARGET[r.cat] }}</span>
          </div>
        </div>
        <div class="goal-right">
          <div class="n-mini" v-for="n in nRows" :key="n.label"><span>{{ n.label }}</span><b>{{ n.val }}</b><i>{{ n.pct }}</i></div>
        </div>
      </div>
      <div class="challenge-tags">
        <span class="ch-tag">土豆</span><span class="ch-tag">鸡蛋</span>
      </div>
    </section>

    <!-- 今日建议：当天摄入对照《中国居民膳食指南》，只由按钮触发，进页面不自动跑 -->
    <section class="card advice-card">
      <div class="card-title">
        <span>🥝 今日建议</span>
        <button class="adv-refresh" v-if="advice" :disabled="advLoading" @click="refreshAdvice">
          {{ advLoading ? '生成中…' : '换一条' }}
        </button>
      </div>
      <div class="f-loading" v-if="advLoading">正在对照膳食指南…</div>
      <template v-else-if="advice">
        <div class="kn-answer">{{ advice }}</div>
        <div class="kn-source" v-for="src in advSources" :key="src.ref">
          <div class="kn-source-head"><b>[{{ src.ref }}]</b> 《{{ src.source }}》· {{ src.section }}</div>
        </div>
      </template>
      <div class="adv-empty" v-else>
        <div class="kn-entry">按今天的记录检索《中国居民膳食指南》，告诉你下一餐该补什么。</div>
        <button class="kn-send" @click="refreshAdvice">{{ advOffline ? '重试' : '生成建议' }}</button>
        <div class="adv-offline" v-if="advOffline">{{ advOffline }}</div>
      </div>
    </section>

    <!-- 三餐 · 专属 -->
    <section class="card">
      <div class="card-head green">三餐 · 专属</div>
      <div class="ex-list" v-if="!exExpanded">
        <div class="ex-item"><span>优质蛋白</span><div><b>0.0g</b><i>0%</i></div></div>
        <div class="ex-item"><span>维生素C</span><div><b>0.0mg</b><i>0%</i></div></div>
        <div class="ex-item"><span>维生素D</span><div><b>0.0µg</b><i>0%</i></div></div>
      </div>
      <div class="ex-list" v-else>
        <div class="ex-item" v-for="n in exNames" :key="n"><span>{{ n }}</span><div><b>0.0</b><i>0%</i></div></div>
      </div>
      <button class="ex-toggle" @click="exExpanded = !exExpanded">{{ exExpanded ? '收起所有' : '展开所有' }}</button>
    </section>

    <!-- 三餐 · 日记 -->
    <section class="diary-section">
      <div class="diary-head"><span class="diary-badge">Dairy</span><h3>三餐 · 日记</h3></div>
      <div class="kiwi-tip">🥝 你已累计记录 <b>{{ streak }}</b> 天，为一个更健康的你喝彩！</div>
      <div>
        <div class="meal-card" v-for="m in mealCards" :key="m.type">
          <div class="m-title">{{ MEAL_ICON[m.type] }} {{ MEAL_LABEL[m.type] }}</div>
          <div class="m-time">推荐时段：{{ MEAL_TIME[m.type] }}</div>
          <div class="m-label">{{ m.hasItems ? `已录：${m.kcal} kcal · ${m.items} 项` : '推荐菜谱：' }}</div>
          <div class="m-tags">
            <span class="m-tag" v-for="(n, i) in (m.hasItems ? m.names : defaultTags)" :key="i">{{ n }}</span>
          </div>
          <button class="m-add" @click="openOverlay('meal')">+</button>
        </div>
      </div>
    </section>
  </div>
</template>
