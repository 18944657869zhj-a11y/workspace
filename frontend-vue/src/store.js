import { reactive } from 'vue'

export const store = reactive({
  // ---- 鉴权 ----
  token: localStorage.getItem('ssj_token') || '',
  user: (() => {
    try {
      return JSON.parse(localStorage.getItem('ssj_user') || 'null')
    } catch {
      return null
    }
  })(),

  // ---- UI 状态 ----
  activeTab: 'home',
  overlays: {
    auth: false,
    meal: false,
    fridge: false,
    eat: false,
    cook: false,
    label: false,
    box: false,
    knowledge: false,
    plan: false,
    profileEdit: false,
  },
  steps: { fridge: 'main', eat: 'main', cook: 'main', label: 'main', box: 'main' },

  // ---- 数据 ----
  profile: null,
  summary: {
    actual: {},
    target: {},
    achievement: {},
    balance_score: 0,
    happiness_index: 0,
    ingredient_variety: { current: 0, target: 12 },
  },
  meals: [],
  trend: null,
  mealPlan: null,
  fridgeAlerts: { count: 0, alerts: [] },
  lastRecognize: null,
})

export function setAuth(token, user) {
  store.token = token || ''
  store.user = user || null
  if (token) localStorage.setItem('ssj_token', token)
  else localStorage.removeItem('ssj_token')
  if (user) localStorage.setItem('ssj_user', JSON.stringify(user))
  else localStorage.removeItem('ssj_user')
}

export function clearAuth() {
  setAuth('', null)
  store.profile = null
  store.meals = []
  store.trend = null
  store.mealPlan = null
}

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
