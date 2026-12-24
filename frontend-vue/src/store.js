import { reactive } from 'vue'

// 本地时区的 YYYY-MM-DD，不能用 toISOString（UTC 会导致凌晨算成前一天）
const localToday = () => new Date().toLocaleDateString('sv-SE')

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
    assistant: false,
    plan: false,
    profileEdit: false,
    usage: false,
  },
  // 新注册用户首次使用强制填写个人信息（健康档案引导模式）
  onboarding: false,
  steps: { fridge: 'main', eat: 'main', cook: 'main', label: 'main', box: 'main', assistant: 'chat', usage: 'list' },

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
  // 已采用的方案：{ date: 'YYYY-MM-DD', meals: { breakfast: { dishes: [菜名], ingredients: [单个食材] } } }
  // 采用不等于真吃了——首页标签只是提示，实际摄入仍以用户拍照/手填的记录为准
  appliedPlan: (() => {
    try {
      const saved = JSON.parse(localStorage.getItem('ssj_applied_plan') || 'null')
      return saved?.date === localToday() ? saved : null
    } catch {
      return null
    }
  })(),
  fridgeAlerts: { count: 0, alerts: [] },
  // 冰箱现有食材名，方案结果据此把「用到的冰箱食材」标成蓝底
  fridgeNames: [],
  // 冰箱备菜单带入烹饪助手的普通食材名，消费一次后清空
  cookPrefill: [],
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
  store.appliedPlan = null
  store.onboarding = false
  store.fridgeNames = []
  store.fridgeAlerts = { count: 0, alerts: [] }
}

// 写入/覆盖某一餐的方案：标签记的是单个食材。食材清空即取消采用
export function applyPlan(mealType, dishes, ingredients) {
  const meals = { ...(store.appliedPlan?.meals || {}) }
  const tags = [...new Set((ingredients || []).filter(Boolean))]
  if (tags.length) meals[mealType] = { dishes: [...new Set(dishes || [])], ingredients: tags }
  else delete meals[mealType]
  store.appliedPlan = Object.keys(meals).length ? { date: localToday(), meals } : null
  localStorage.setItem('ssj_applied_plan', JSON.stringify(store.appliedPlan))
}

export const CAT_TARGET = { 谷薯: 3, 蔬果: 4, 肉蛋: 3, 其他: 2 }

// 常备调味料不算「用到了冰箱食材」：标蓝没意义，还会让数量虚高
const SEASONINGS = [
  '盐', '糖', '冰糖', '油', '食用油', '橄榄油', '香油', '生抽', '老抽', '酱油', '醋', '料酒',
  '蚝油', '淀粉', '生粉', '姜', '生姜', '蒜', '大蒜', '葱', '小葱', '大葱', '花椒', '八角',
  '干辣椒', '辣椒', '胡椒', '味精', '鸡精', '豆瓣酱', '番茄酱',
]

// 只认同名或前后缀差异（鸡胸 / 鸡胸肉），不做双向包含——否则「盐」会被「盐焗鸡」吞掉
export const isFridgeItem = (name) => {
  const n = (name || '').trim()
  if (!n || SEASONINGS.includes(n)) return false
  return (store.fridgeNames || []).some((raw) => {
    const f = (raw || '').trim()
    if (!f) return false
    return f === n || (f.length >= 2 && n.startsWith(f)) || (n.length >= 2 && f.startsWith(n))
  })
}

export const MEAL_LABEL = { breakfast: '早餐', lunch: '午餐', dinner: '晚餐', snack: '其他' }
export const MEAL_TIME = { breakfast: '07:00 - 09:00', lunch: '11:30 - 13:30', dinner: '17:30 - 19:30', snack: '加餐' }
export const MEAL_ICON = { breakfast: '🥛', lunch: '🍛', dinner: '🍜', snack: '🍟' }
// 方案页给的是中文餐次，写回日记要转成 meal_type 的 key
export const MEAL_KEY = { 早餐: 'breakfast', 午餐: 'lunch', 晚餐: 'dinner', 加餐: 'snack' }

// 营养指标：主页指标、档案页目标、周记复盘共用同一份口径与顺序
export const NUTRIENT_ROWS = [
  { key: 'calories', label: '热量', unit: 'kcal' },
  { key: 'protein_g', label: '蛋白质', unit: 'g' },
  { key: 'fat_g', label: '脂肪', unit: 'g' },
  { key: 'carbs_g', label: '碳水化合物', unit: 'g' },
  { key: 'fiber_g', label: '膳食纤维', unit: 'g' },
]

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
