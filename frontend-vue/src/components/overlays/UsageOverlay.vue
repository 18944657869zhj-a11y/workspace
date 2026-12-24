<script setup>
import { computed, ref, watch } from 'vue'
import { closeOverlay, store, MEAL_LABEL } from '../../store'
import { deleteUsageRecord, getUsageRecord, listUsageRecords } from '../../api'
import { USAGE_FEATURES, featureMeta, formatUsageTime, usageDayKey, usageDayLabel } from '../../usage'
import { labelResultHtml, rzFoodsHtml, rzSummaryHtml } from '../../result-html'
import { toast } from '../../ui'
import AssistantMarkdown from './AssistantMarkdown.vue'

const PAGE_SIZE = 20
const items = ref([])
const total = ref(0)
const counts = ref({})
const loading = ref(false)
const loadingMore = ref(false)
const featureFilter = ref('')
const detail = ref(null)
const detailLoading = ref(false)

const allCount = computed(() => Object.values(counts.value).reduce((sum, n) => sum + (Number(n) || 0), 0))

const filterTabs = computed(() => {
  const tabs = [{ key: '', label: '全部', count: allCount.value }]
  const seen = new Set()
  for (const key of Object.keys(USAGE_FEATURES)) {
    if (counts.value[key]) {
      tabs.push({ key, label: featureMeta(key).name, icon: featureMeta(key).icon, count: counts.value[key] })
      seen.add(key)
    }
  }
  for (const [key, count] of Object.entries(counts.value)) {
    if (!count || seen.has(key)) continue
    tabs.push({ key, label: featureMeta(key).name, icon: featureMeta(key).icon, count })
  }
  return tabs
})

// 列表按天分组展示，时间倒序与后端一致
const grouped = computed(() => {
  const map = new Map()
  for (const it of items.value) {
    const key = usageDayKey(it.created_at)
    if (!map.has(key)) map.set(key, { key, label: usageDayLabel(key), items: [] })
    map.get(key).items.push(it)
  }
  return [...map.values()]
})

const fetchPage = async (replace) => {
  if (replace) {
    loading.value = true
    items.value = []
  } else {
    loadingMore.value = true
  }
  const offset = replace ? 0 : items.value.length
  const data = await listUsageRecords({
    feature_key: featureFilter.value,
    limit: PAGE_SIZE,
    offset,
  })
  items.value = replace ? data.items || [] : [...items.value, ...(data.items || [])]
  total.value = data.total || 0
  counts.value = data.counts || {}
  loading.value = false
  loadingMore.value = false
}

const selectFilter = (key) => {
  if (featureFilter.value === key) return
  featureFilter.value = key
  fetchPage(true)
}

const loadMore = () => {
  if (loadingMore.value || items.value.length >= total.value) return
  fetchPage(false)
}

const openDetail = async (it) => {
  detail.value = { ...it, payload: null }
  store.steps.usage = 'detail'
  detailLoading.value = true
  const data = await getUsageRecord(it.id)
  if (data) detail.value = data
  detailLoading.value = false
}

const backToList = () => {
  detail.value = null
  store.steps.usage = 'list'
}

const onDelete = async () => {
  if (!detail.value?.id) return
  if (!window.confirm('确定删除这条使用记录吗？删除后无法恢复。')) return
  const ok = await deleteUsageRecord(detail.value.id)
  if (!ok) return toast('删除失败，请重试')
  toast('使用记录已删除')
  detail.value = null
  store.steps.usage = 'list'
  await fetchPage(true)
}

watch(
  () => store.overlays.usage,
  (open) => {
    if (!open) return
    detail.value = null
    featureFilter.value = ''
    store.steps.usage = 'list'
    fetchPage(true)
  }
)

// ---- 详情渲染辅助：按功能类型读取结果快照 ----
const payload = computed(() => detail.value?.payload || {})
const recognizeResult = computed(() => payload.value.result || null)
const foodsHtml = computed(() =>
  recognizeResult.value?.foods?.length ? rzFoodsHtml(recognizeResult.value) : ''
)
const summaryHtml = computed(() =>
  recognizeResult.value?.summary ? rzSummaryHtml(recognizeResult.value) : ''
)
const labelHtml = computed(() => (payload.value.result ? labelResultHtml(payload.value.result) : ''))
const recipeDishes = computed(
  () => payload.value.dishes || payload.value.parsed?.dishes || []
)
const recipeTip = computed(() => payload.value.tip || payload.value.parsed?.tip || '')
const recipeTotal = computed(() => payload.value.total || payload.value.parsed?.total || '')
const planData = computed(() => payload.value.plan || null)
const reportData = computed(() => payload.value.report || null)
const fridgeItems = computed(() => payload.value.items || [])
</script>

<template>
  <div class="overlay feature usage-overlay" :class="{ open: store.overlays.usage }">
    <div class="feature-panel usage-panel">
      <!-- ===== 列表 ===== -->
      <template v-if="!detail">
        <div class="f-hero usage-hero">
          <div class="f-back" @click="closeOverlay('usage')">←</div>
          <div class="f-title">功能使用记录</div>
          <div class="hero-row">
            <div class="f-desc big">每一次识别、推荐与生成都会记录在这里，随时回看历史结果。</div>
            <div class="hero-art">🧾</div>
          </div>
        </div>
        <div class="f-body usage-body">
          <div class="usage-filters">
            <button
              v-for="t in filterTabs"
              :key="t.key"
              type="button"
              class="usage-filter"
              :class="{ on: featureFilter === t.key }"
              @click="selectFilter(t.key)"
            >
              <span v-if="t.icon">{{ t.icon }}</span>{{ t.label }}
              <i class="usage-filter-count">{{ t.count }}</i>
            </button>
          </div>

          <div v-if="loading" class="f-loading">🥝 正在加载使用记录…</div>
          <template v-else>
            <div v-if="!items.length" class="usage-empty">
              <div class="usage-empty-icon">🧾</div>
              <div class="usage-empty-title">还没有使用记录</div>
              <div class="usage-empty-sub">去拍照识餐、食查查、吃什么呢等页面体验一次，结果会自动记录到这里。</div>
            </div>
            <template v-for="group in grouped" :key="group.key">
              <div class="usage-day">{{ group.label }}</div>
              <div class="usage-item" v-for="it in group.items" :key="it.id" @click="openDetail(it)">
                <span class="usage-icon">{{ featureMeta(it.feature_key).icon }}</span>
                <div class="usage-main">
                  <div class="usage-title-row">
                    <b>{{ it.title || it.feature_name }}</b>
                    <span class="usage-feature">{{ it.feature_name }}</span>
                  </div>
                  <div class="usage-summary" v-if="it.summary">{{ it.summary }}</div>
                  <div class="usage-time">{{ formatUsageTime(it.created_at) }}</div>
                </div>
                <span class="usage-chev">›</span>
              </div>
            </template>
            <button
              v-if="items.length < total"
              class="btn btn-dark usage-more"
              :disabled="loadingMore"
              @click="loadMore"
            >{{ loadingMore ? '加载中...' : `加载更多（剩余 ${total - items.length} 条）` }}</button>
          </template>
        </div>
      </template>

      <!-- ===== 详情 ===== -->
      <template v-else>
        <div class="f-hero usage-hero">
          <div class="f-back" @click="backToList">←</div>
          <div class="f-title">{{ detail.feature_name || featureMeta(detail.feature_key).name }}</div>
        </div>
        <div class="f-body usage-body usage-detail">
          <div class="usage-detail-head">
            <div class="usage-detail-icon">{{ featureMeta(detail.feature_key).icon }}</div>
            <div class="usage-detail-info">
              <div class="usage-detail-title">{{ detail.title || detail.feature_name }}</div>
              <div class="usage-detail-meta">{{ formatUsageTime(detail.created_at) }}</div>
              <div class="usage-detail-summary" v-if="detail.summary">{{ detail.summary }}</div>
            </div>
            <button type="button" class="usage-del" @click="onDelete">删除</button>
          </div>

          <div v-if="detailLoading" class="f-loading">🥝 正在加载生成结果…</div>
          <template v-else>
            <!-- 拍照识餐 / 手动记餐 -->
            <template v-if="detail.feature_key === 'meal_recognize'">
              <div class="usage-detail-tags">
                <span class="rr-pill">🍽 {{ MEAL_LABEL[payload.meal_type] || payload.meal_type || '一餐' }}</span>
                <span class="rr-pill" v-if="payload.method === 'photo'">📷 拍照识别</span>
                <span class="rr-pill" v-else-if="payload.method === 'manual'">✍️ 手动填写</span>
              </div>
              <template v-if="recognizeResult">
                <div class="rz-indices">
                  <div class="index-card balance">
                    <div class="index-label">膳食指数</div>
                    <div class="index-value"><b>{{ recognizeResult.balance_score ?? '-' }}</b>/10</div>
                  </div>
                  <div class="index-card happy">
                    <div class="index-label">快乐指数</div>
                    <div class="index-value"><b>{{ recognizeResult.happiness_index ?? '-' }}</b>/10</div>
                  </div>
                </div>
                <div class="card" v-if="foodsHtml" v-html="foodsHtml"></div>
                <div class="card" v-if="summaryHtml" v-html="summaryHtml"></div>
                <div class="card comment" v-if="recognizeResult.comment">
                  <div class="card-title">膳食点评</div>
                  <p>{{ recognizeResult.comment }}</p>
                </div>
              </template>
              <div class="disclaimer">以上内容为 AI 识别信息，仅供参考</div>
            </template>

            <!-- 食查查配料表 -->
            <template v-else-if="detail.feature_key === 'label_check'">
              <div v-if="labelHtml" v-html="labelHtml"></div>
              <div v-else class="usage-fallback">这次没有保存可展示的配料表结果。</div>
            </template>

            <!-- 吃什么呢 / 烹饪助手 -->
            <template v-else-if="detail.feature_key === 'what_to_eat' || detail.feature_key === 'cook_assistant'">
              <div class="usage-detail-tags">
                <span class="rr-pill" v-if="payload.meal_type">🍽 {{ payload.meal_type }}</span>
                <span class="rr-pill" v-if="payload.skill">👨‍🍳 {{ payload.skill }}</span>
                <span class="rr-pill" v-if="payload.people_count || payload.people">👥 {{ payload.people_count || payload.people }}人</span>
                <span class="rr-pill" v-if="payload.eat_style">🎨 {{ payload.eat_style }}</span>
                <span class="rr-pill" v-if="payload.ingredients?.length">🧺 {{ payload.ingredients.join('、') }}</span>
              </div>
              <template v-if="payload.order">
                <div class="rr-card" v-for="(x, i) in payload.order.dishes || []" :key="i">
                  <div class="rr-head">
                    <span class="rr-no">{{ i + 1 }}</span>
                    <div class="rr-name">{{ x.name }}</div>
                    <span class="risk-level" :class="x.recommend ? '低' : '高'">{{ x.recommend ? '推荐' : '少点' }}</span>
                  </div>
                  <div class="rr-reason" v-if="x.reason">💡 {{ x.reason }}</div>
                </div>
                <div class="rr-tip" v-if="payload.order.pairing">💡 {{ payload.order.pairing }}</div>
              </template>
              <template v-else>
                <div class="rr-card" v-for="(d, i) in recipeDishes" :key="i">
                  <div class="rr-head">
                    <span class="rr-no">{{ i + 1 }}</span>
                    <div class="rr-name">{{ d.name }}</div>
                    <span class="rr-time" v-if="d.timeMin">⏱ {{ d.timeMin }} 分钟</span>
                    <span class="rr-time" v-if="d.kcal">🔥 {{ d.kcal }} kcal</span>
                  </div>
                  <div class="rr-ing" v-if="d.ingredients?.length">
                    <span class="rr-chip" v-for="ing in d.ingredients" :key="ing">{{ ing }}</span>
                  </div>
                  <div class="rr-amount" v-if="detail.feature_key === 'cook_assistant' && d.amount">⚖️ {{ d.amount }}</div>
                  <div class="rr-reason" v-if="detail.feature_key === 'what_to_eat' && d.reason">💡 {{ d.reason }}</div>
                  <ol class="rr-steps" v-if="d.steps?.length">
                    <li v-for="(st, j) in d.steps" :key="j">{{ st }}</li>
                  </ol>
                </div>
                <div class="rr-total" v-if="recipeTotal">{{ recipeTotal }}</div>
                <div class="rr-tip" v-if="recipeTip">💡 {{ recipeTip }}</div>
                <div class="card" v-if="!recipeDishes.length && payload.text">
                  <p class="usage-raw-text">{{ payload.text }}</p>
                </div>
              </template>
            </template>

            <!-- 抽卡盲盒 -->
            <template v-else-if="detail.feature_key === 'blind_box'">
              <div class="usage-detail-tags">
                <span class="rr-pill" v-if="payload.mood">😊 {{ payload.mood }}</span>
              </div>
              <div class="card usage-box-html" v-if="payload.html" v-html="payload.html"></div>
              <div v-else class="usage-fallback">这次没有保存可展示的盲盒结果。</div>
            </template>

            <!-- 冰箱管家 -->
            <template v-else-if="detail.feature_key === 'fridge'">
              <div class="usage-detail-tags">
                <span class="rr-pill">{{ payload.action === 'prep' ? '🧺 备菜单带入烹饪助手' : '📷 拍照识别物品' }}</span>
              </div>
              <div class="card usage-fridge-list" v-if="fridgeItems.length">
                <div class="usage-fridge-item" v-for="(it, i) in fridgeItems" :key="i">
                  <div>
                    <b>{{ it.name }}</b>
                    <small>{{ it.quantity || '1 份' }} · {{ it.location || '冷藏' }} · {{ it.category || '其他' }}</small>
                  </div>
                  <span v-if="it.expiry_date" class="usage-fridge-exp">到期 {{ it.expiry_date }}</span>
                </div>
              </div>
              <div v-else class="usage-fallback">这次没有记录到具体物品。</div>
            </template>

            <!-- 膳食方案 -->
            <template v-else-if="detail.feature_key === 'meal_plan'">
              <template v-if="planData">
                <div class="usage-detail-tags">
                  <span class="rr-pill">{{ planData.plan_type === 'week' ? '🗓️ 一周方案' : '📅 一日方案' }}</span>
                  <span class="rr-pill" v-if="planData.variety_count">🥬 覆盖 {{ planData.variety_count }} 种食材</span>
                </div>
                <section class="card" v-if="planData.summary_text">
                  <div class="card-title">📋 方案总览</div>
                  <p class="usage-raw-text">{{ planData.summary_text }}</p>
                </section>
                <section class="card" v-for="day in planData.days || []" :key="day.day_index">
                  <div class="card-title">第 {{ day.day_index }} 天</div>
                  <div
                    class="rz-food-item"
                    style="align-items:flex-start;gap:8px"
                    v-for="(m, i) in day.meals || []"
                    :key="m.id || `${day.day_index}-${i}`"
                  >
                    <div style="flex:1">
                      <div class="rz-food-name">{{ MEAL_LABEL[m.meal_type] || m.meal_type }} · {{ m.dish_name }}</div>
                      <div class="rz-food-sub" v-if="m.ingredients?.length">食材：{{ m.ingredients.join('、') }}</div>
                      <div class="rz-food-sub">
                        约 {{ Math.round(m.calories || 0) }} kcal<template v-if="m.tip"> · {{ m.tip }}</template>
                      </div>
                    </div>
                  </div>
                </section>
              </template>
              <div v-else class="usage-fallback">这次没有保存方案详情。</div>
            </template>

            <!-- 营养周报 -->
            <template v-else-if="detail.feature_key === 'weekly_report'">
              <div class="card" v-if="reportData">
                <div class="card-title">📊 本周营养复盘</div>
                <p style="font-size:14px;line-height:1.7;margin:6px 0">{{ reportData.summary }}</p>
                <div v-if="reportData.over_items?.length" class="muted" style="color:#d93025">
                  ⚠️ 偏高项：{{ reportData.over_items.join('、') }}
                </div>
                <div v-if="reportData.under_items?.length" class="muted" style="color:#e37400">
                  💡 待补充：{{ reportData.under_items.join('、') }}
                </div>
                <ul style="margin:8px 0 0 18px;font-size:13px;line-height:1.7">
                  <li v-for="(tip, idx) in reportData.next_week_tips || []" :key="idx">{{ tip }}</li>
                </ul>
              </div>
              <div v-else class="usage-fallback">这次没有保存周报内容。</div>
            </template>

            <!-- 健康助手问答 -->
            <template v-else-if="detail.feature_key === 'assistant'">
              <div class="card usage-qa">
                <div class="usage-qa-q" v-if="payload.question">
                  <span class="usage-qa-avatar">我</span>
                  <span>{{ payload.question }}</span>
                </div>
                <div class="usage-qa-a">
                  <span class="usage-qa-avatar bot">🥝</span>
                  <div class="usage-qa-md">
                    <AssistantMarkdown :text="payload.answer || detail.summary || ''" />
                  </div>
                </div>
                <div v-if="payload.sources?.length" class="asst-sources">
                  <div v-for="(s, si) in payload.sources" :key="si" class="asst-source">
                    [{{ s.ref || si + 1 }}] {{ s.source }} · {{ s.section }}
                  </div>
                </div>
              </div>
            </template>

            <!-- 其他 / 兜底 -->
            <template v-else>
              <div class="card">
                <p class="usage-raw-text">{{ detail.summary || '暂无更多详情' }}</p>
              </div>
            </template>
          </template>
          <div class="disclaimer">历史记录为当时生成结果的快照，仅供参考</div>
        </div>
      </template>
    </div>
  </div>
</template>
