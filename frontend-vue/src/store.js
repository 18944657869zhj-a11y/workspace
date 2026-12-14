import { reactive } from 'vue'

// 全局响应式状态：替代原 app.js 的全局 state 对象
export const store = reactive({
  // ---- UI 状态 ----
  activeTab: 'home',
  overlays: { meal: false, fridge: false, eat: false, cook: false, label: false, box: false },
  steps: { fridge: 'main', eat: 'main', cook: 'main', label: 'main', box: 'main' },
  // ---- 数据 ----
  summary: {
    actual: {}, target: {}, achievement: {},
    balance_score: 0, happiness_index: 0,
    ingredient_variety: { current: 0, target: 12 },
  },
  meals: [],
  lastRecognize: null,
})

export const CAT_TARGET = { 谷薯: 3, 蔬果: 4, 肉蛋: 3, 其他: 2 }

export const MEAL_LABEL = { breakfast: '早餐', lunch: '午餐', dinner: '晚餐', snack: '其他' }
export const MEAL_TIME = { breakfast: '07:00 - 09:00', lunch: '11:30 - 13:30', dinner: '17:30 - 19:30', snack: '加餐' }
export const MEAL_ICON = { breakfast: '🥛', lunch: '🍛', dinner: '🍜', snack: '🍟' }

export const STATE_LABEL = { expired: '已过期', expiring: '临期', soon: '即将到期', fresh: '新鲜' }

// ---- UI 操作 ----
export const openOverlay = (name, step) => {
  store.overlays[name] = true
  if (step) store.steps[name] = step
}
export const closeOverlay = (name) => { store.overlays[name] = false }
export const closeAllOverlays = () => {
  Object.keys(store.overlays).forEach((k) => (store.overlays[k] = false))
}
export const setStep = (name, step) => { store.steps[name] = step }
export const switchTab = (tab) => { store.activeTab = tab }
