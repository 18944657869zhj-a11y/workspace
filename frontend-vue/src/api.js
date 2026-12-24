import { clearAuth, setAuth, store } from './store'

// 本机开发仍直连后端，避免 Vite 代理把 SSE 攒成整包；
// 局域网设备访问时改成同域 /api，由 Vite 代理转发到本机后端（免后端暴露与 CORS）。
const isLocalHost = ['localhost', '127.0.0.1', '::1'].includes(window.location.hostname)

export const API_BASE =
  import.meta.env.VITE_API_BASE ||
  (import.meta.env.DEV && isLocalHost ? 'http://127.0.0.1:8000/api' : '/api')

// 请求容错：自动注入 Bearer Token；401 时清理会话并唤起登录；网络失败兜底为 code:-1
export const safeJson = async (url, opts = {}) => {
  try {
    const headers = { ...(opts.headers || {}) }
    if (store.token && !headers.Authorization) {
      headers.Authorization = `Bearer ${store.token}`
    }
    const r = await fetch(url, { ...opts, headers })
    if (r.status === 401) {
      clearAuth()
      store.overlays.auth = true
      return { code: 40100, unauthorized: true, data: null, message: '请先登录' }
    }
    return await r.json()
  } catch {
    return { code: -1, offline: true, data: null, message: '服务暂不可用，请检查网络或后端连接' }
  }
}

export const post = (path, body) =>
  safeJson(API_BASE + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  })

export const put = (path, body) =>
  safeJson(API_BASE + path, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  })

export const get = (path) => safeJson(API_BASE + path)

export const del = (path) => safeJson(API_BASE + path, { method: 'DELETE' })

// 上传前客户端等比压缩图片（长边 <= 1600px），降低流量与 VLM 耗时
export async function compressImage(file, maxSide = 1600, quality = 0.85) {
  if (!file || !file.type?.startsWith('image/')) return file
  try {
    const bmp = await createImageBitmap(file)
    const scale = Math.min(1, maxSide / Math.max(bmp.width, bmp.height))
    if (scale >= 1 && file.size <= 1.5 * 1024 * 1024) {
      bmp.close()
      return file
    }
    const canvas = document.createElement('canvas')
    canvas.width = Math.round(bmp.width * scale)
    canvas.height = Math.round(bmp.height * scale)
    const ctx = canvas.getContext('2d')
    ctx.drawImage(bmp, 0, 0, canvas.width, canvas.height)
    bmp.close()
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', quality))
    return blob ? new File([blob], (file.name || 'photo').replace(/\.\w+$/, '.jpg'), { type: 'image/jpeg' }) : file
  } catch {
    return file
  }
}

export { DISCLAIMER } from './result-html'

// ==================== 鉴权与档案 ====================
export async function authLogin(username, password) {
  const d = await post('/auth/login', { username, password })
  if (d?.code === 0) setAuth(d.data.access_token, d.data.user)
  return d
}

export async function authRegister(username, password, nickname) {
  const d = await post('/auth/register', { username, password, nickname })
  if (d?.code === 0) setAuth(d.data.access_token, d.data.user)
  return d
}

export async function authDemoLogin() {
  const d = await post('/auth/demo', {})
  if (d?.code === 0) setAuth(d.data.access_token, d.data.user)
  return d
}

export async function loadProfile() {
  const d = await safeJson(`${API_BASE}/profile`)
  if (d?.code === 0) store.profile = d.data
  return d
}

export async function saveProfile(payload) {
  const d = await put('/profile', payload)
  if (d?.code === 0) {
    store.profile = d.data
    await loadHome()
  }
  return d
}

// ==================== 首页数据 ====================
export async function loadHome() {
  if (!store.token) return
  const [s, m, t, f] = await Promise.all([
    safeJson(`${API_BASE}/nutrition/summary`),
    safeJson(`${API_BASE}/meals/today`),
    safeJson(`${API_BASE}/nutrition/trend?days=7`),
    safeJson(`${API_BASE}/fridge/alerts`),
  ])
  if (s?.code === 0) store.summary = s.data
  if (m?.code === 0) store.meals = m.data.meals || []
  if (t?.code === 0) store.trend = t.data
  if (f?.code === 0) store.fridgeAlerts = f.data
}

export async function generateWeeklyReport() {
  const d = await post('/nutrition/weekly-report', {})
  return d
}

// ==================== 个性化膳食方案 ====================
export async function loadLatestPlan() {
  const d = await safeJson(`${API_BASE}/meal-plan/latest`)
  if (d?.code === 0) store.mealPlan = d.data.plan
  return d
}

export async function generateMealPlan(planType = 'day', useFridge = true) {
  const d = await post('/meal-plan/generate', { plan_type: planType, use_fridge: useFridge })
  if (d?.code === 0) store.mealPlan = d.data
  return d
}

export async function previewMealPlan(planType = 'week', useFridge = true) {
  return post('/meal-plan/preview', { plan_type: planType, use_fridge: useFridge })
}

export async function saveMealPlan(draft) {
  const d = await post('/meal-plan/save', draft || {})
  if (d?.code === 0) store.mealPlan = d.data
  return d
}

export async function replacePlanItem(itemId, reason = '换个口味') {
  return post(`/meal-plan/items/${itemId}/replace`, { reason })
}

export async function previewReplacePlanItem(itemId, reason = '换个口味') {
  return post(`/meal-plan/items/${itemId}/preview-replace`, { reason })
}

export async function applyReplacePlanItem(itemId, draft) {
  return post(`/meal-plan/items/${itemId}/apply-replace`, draft || {})
}

// ==================== 通用 ====================
// 本地时区的 YYYY-MM-DD。toISOString 是 UTC，早上 8 点前会算成前一天
export function localDate(date = new Date()) {
  return date.toLocaleDateString('sv-SE')
}

// SSE 流式请求：逐事件回调（stage 真实进度 / delta 文本增量 / result 最终结果）
// 返回 false 表示后端不可用，调用方走离线示例
export async function streamPost(path, body, onEvent) {
  try {
    const headers = store.token ? { Authorization: `Bearer ${store.token}` } : {}
    let payload = body
    if (body && !(body instanceof FormData)) {
      headers['Content-Type'] = 'application/json'
      payload = JSON.stringify(body)
    }
    const res = await fetch(`${API_BASE}${path}`, { method: 'POST', body: payload, headers })
    if (res.status === 401) {
      clearAuth()
      store.overlays.auth = true
      return false
    }
    if (!res.ok || !res.body) return false
    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let cut = buffer.indexOf('\n\n')
      while (cut >= 0) {
        const line = buffer.slice(0, cut).split('\n').find((l) => l.startsWith('data: '))
        buffer = buffer.slice(cut + 2)
        if (line) {
          onEvent(JSON.parse(line.slice(6)))
          await Promise.resolve()
        }
        cut = buffer.indexOf('\n\n')
      }
    }
    return true
  } catch {
    return false
  }
}

// 把流式返回的菜谱文本拆成结构化卡片：菜品 / 食材 / 步骤 / 总耗时 / 小提示。
// 后端提示词规定了这几行格式，边生成边解析就能边出卡片，不必等全文。
export function parseRecipeText(text = '') {
  const dishes = []
  let tip = ''
  let total = ''
  let collecting = false // 「做法及耗时：」后面可能是一整行，也可能是多行分步
  for (const raw of text.split('\n')) {
    const line = raw.trim()
    if (!line) continue
    const dish = dishes.at(-1)
    let m
    if ((m = line.match(/^菜品\s*\d*\s*[:：]\s*(.+)$/))) {
      collecting = false
      dishes.push({ name: m[1], ingredients: [], amount: '', reason: '', steps: [], timeMin: 0, kcal: 0 })
    } else if (dish && (m = line.match(/^食材\s*[:：]\s*(.+)$/))) {
      collecting = false
      dish.ingredients = splitIngredient(m[1])
    } else if (dish && (m = line.match(/^用量\s*[:：]\s*(.+)$/))) {
      collecting = false
      dish.amount = m[1]
    } else if (dish && (m = line.match(/^理由\s*[:：]\s*(.+)$/))) {
      collecting = false
      dish.reason = m[1]
    } else if (dish && (m = line.match(/^耗时\s*[:：]\s*(.+)$/))) {
      collecting = false
      readCost(dish, m[1])
    } else if (dish && (m = line.match(/^做法(?:及耗时)?\s*[:：]\s*(.*)$/))) {
      collecting = true
      if (m[1].trim()) pushSteps(dish, m[1])
    } else if (dish && (m = line.match(/^总耗时\s*[:：]?\s*约?\s*(\d+)/))) {
      dish.timeMin = Number(m[1])
    } else if ((m = line.match(/^合计\s*[:：]\s*(.+)$/))) {
      collecting = false
      total = m[1]
    } else if ((m = line.match(/^(?:小提示|提示|营养提示)\s*[:：]\s*(.+)$/))) {
      collecting = false
      tip = m[1]
    } else if (collecting && dish) {
      pushSteps(dish, line) // 模型把步骤拆成多行时也要接住
    }
  }
  return { dishes, tip, total }
}

const splitNames = (s) => s.split(/[、,，;；]/).map((x) => x.trim()).filter(Boolean)

// 食材里的括号补充说明（「干辣椒（常备调料，请确认」）不该被当成两样食材
const splitIngredient = (s) => splitNames(s.replace(/（[^）]*）|\([^)]*\)/g, ''))

// 「耗时：25分钟 · 约350kcal」：时间和热量各自抽数字
function readCost(dish, text) {
  dish.timeMin = Number(text.match(/(\d+)\s*分钟/)?.[1] || 0)
  dish.kcal = Number(text.match(/(\d+)\s*(?:kcal|千卡)/i)?.[1] || 0)
}

// 步骤只按分号断句，逗号是句子里的停顿，不能切（否则「番茄洗净，切成小块」会被拆成两条）
function pushSteps(dish, chunk) {
  const time = chunk.match(/总耗时\s*约?\s*(\d+)/)
  if (time) dish.timeMin = Number(time[1])
  const parts = chunk
    .split(/[;；]/)
    .map((s) => s.trim())
    .filter((s) => s && !s.includes('总耗时'))
    .map((s) => s.replace(/^第[一二三四五六七八九十\d]+步[:：]?\s*/, '').replace(/[。.，,]+$/, ''))
  dish.steps.push(...parts.filter(Boolean))
}

// 单道菜换一换：拿回替换后的那张卡片，其余菜不动
export async function replaceDish(payload) {
  const d = await post('/what-to-eat/recipes/replace', payload)
  if (d?.code === 0) return d.data
  throw new Error(d?.message || '换菜失败，请重试')
}

// ==================== 识图 ====================
// 按当前时间推断餐次，避免一律记成午餐
export function guessMealType(now = new Date()) {
  const hour = now.getHours()
  if (hour >= 5 && hour < 10) return 'breakfast'
  if (hour >= 10 && hour < 16) return 'lunch'
  if (hour >= 16 && hour < 22) return 'dinner'
  return 'snack'
}

export async function recognize(file, mealType = guessMealType()) {
  const compressed = await compressImage(file)
  const fd = new FormData()
  fd.append('image', compressed)
  fd.append('meal_type', mealType)
  const d = await safeJson(`${API_BASE}/recognize/food`, { method: 'POST', body: fd })
  if (d?.code === 0) return d.data
  throw new Error(d?.message || '食物识别失败，请重试')
}

// 无图直接填：交给后端同一套匹配与营养换算，返回结构与拍照识别一致
export async function analyzeManual(foods, mealType = guessMealType(), peopleCount = 1) {
  const d = await post('/recognize/manual', {
    meal_type: mealType,
    people_count: peopleCount,
    foods: foods.map((f) => ({
      name: f.name,
      weight_g: Number(f.weight_g) || 0,
      quantity: f.quantity || '',
      unit: f.unit || '',
      ingredients: f.ingredients || '',
    })),
  })
  if (d?.code === 0) return d.data
  throw new Error(d?.message || '分析失败，请重试')
}

export async function saveMeal(rec, mealType = guessMealType()) {
  const d = await post('/meals', {
    meal_date: localDate(),
    meal_type: mealType,
    source: 'recognition',
    items: rec.foods.filter((f) => f.nutrition).map((f) => ({
      name: f.name, category: f.category, weight_g: f.weight_g,
      calories: f.nutrition.calories, protein_g: f.nutrition.protein_g,
      fat_g: f.nutrition.fat_g, carbs_g: f.nutrition.carbs_g, fiber_g: f.nutrition.fiber_g,
    })),
  })
  if (d?.code === 0) return loadHome()
  throw new Error(d?.message || '保存失败，请重试')
}

// ==================== 四季折线图 ====================
export function trendSvgHtml(points) {
  const list = Array.isArray(points) && points.length >= 2 ? points : null
  const days = list ? list.length : 7
  const happy = list ? list.map((p) => (p.happiness_index || 0) * 10) : [0, 0, 0, 0, 0, 0, 0]
  const balance = list ? list.map((p) => (p.balance_score || 0) * 10) : [0, 0, 0, 0, 0, 0, 0]
  const W = 300, H = 160
  const pt = (arr) => arr.map((v, i) => `${(i / (days - 1)) * (W - 10) + 5},${H - 10 - (v / 100) * (H - 20)}`).join(' ')
  return `
    <polyline points="${pt(happy)}" fill="none" stroke="#ffb84d" stroke-width="2"/>
    <polyline points="${pt(balance)}" fill="none" stroke="#7ed957" stroke-width="2"/>
    ${happy.map((v, i) => `<circle cx="${(i / (days - 1)) * (W - 10) + 5}" cy="${H - 10 - (v / 100) * (H - 20)}" r="3" fill="#ffb84d"/>`).join('')}
    ${balance.map((v, i) => `<circle cx="${(i / (days - 1)) * (W - 10) + 5}" cy="${H - 10 - (v / 100) * (H - 20)}" r="3" fill="#7ed957"/>`).join('')}`
}

// ==================== 食韵 ====================
export async function getShiyun(day) {
  const q = day ? `?date=${encodeURIComponent(day)}` : ''
  return get(`/shiyun${q}`)
}

// ==================== 营养知识问答（RAG） ====================
// 成功返回 { answer, sources }；失败返回 { offline: true, message }，由调用方提示
export async function askKnowledge(question, topK = 4) {
  const d = await post('/knowledge/ask', { question, top_k: topK })
  if (d?.code === 0) return d.data
  return { offline: true, message: d?.message || '问答服务暂不可用' }
}

export async function askAssistant(message, sessionId = null) {
  const body = { message }
  if (sessionId) body.session_id = sessionId
  const d = await post('/assistant/chat', body)
  if (d?.code === 0) return d.data
  return { offline: true, answer: d?.message || '助手暂不可用', intent: 'guide', sources: [] }
}

export async function streamAssistant(message, sessionId, onEvent) {
  const body = { message }
  if (sessionId) body.session_id = sessionId
  return streamPost('/assistant/chat/stream', body, onEvent)
}

export async function resumeAssistant(sessionId, decisions, onEvent) {
  return streamPost('/assistant/chat/resume/stream', { session_id: sessionId, decisions }, onEvent)
}

export async function loadAssistantPending(sessionId) {
  const d = await get(`/assistant/sessions/${sessionId}/pending`)
  return d?.code === 0 ? d.data.pending : null
}

export async function listAssistantSessions() {
  const d = await get('/assistant/sessions')
  return d?.code === 0 ? d.data.items || [] : []
}

export async function createAssistantSession(title = '新对话') {
  const d = await post('/assistant/sessions', { title })
  return d?.code === 0 ? d.data : null
}

export async function loadAssistantHistory(sessionId) {
  const d = await get(`/assistant/sessions/${sessionId}/messages`)
  return d?.code === 0 ? d.data : null
}

export async function deleteAssistantSession(sessionId) {
  const d = await del(`/assistant/sessions/${sessionId}`)
  return d?.code === 0
}

// ==================== 冰箱 ====================
// ==================== 长期记忆管理 ====================
export async function loadMemories() {
  return get('/assistant/memories')
}

export async function createMemory(payload) {
  return post('/assistant/memories', payload)
}

export async function updateMemory(memoryId, payload) {
  return put(`/assistant/memories/${memoryId}`, payload)
}

export async function deleteMemory(memoryId) {
  return del(`/assistant/memories/${memoryId}`)
}

export async function loadFridge() {
  const d = await safeJson(`${API_BASE}/fridge/ingredients`)
  const data = d?.code === 0 ? d.data : { items: [], counts: {} }
  // 冰箱食材名存一份到 store，方案结果据此判断哪些食材是「你冰箱里有的」
  store.fridgeNames = (data.items || []).filter((it) => it.item_type !== 'leftover').map((it) => it.name)
  return data
}

export const deleteFridgeItem = (id) =>
  safeJson(`${API_BASE}/fridge/ingredients/${id}`, { method: 'DELETE' })

// ==================== 功能使用记录 ====================
export async function listUsageRecords({ feature_key = '', limit = 20, offset = 0 } = {}) {
  const params = new URLSearchParams()
  if (feature_key) params.set('feature_key', feature_key)
  params.set('limit', String(limit))
  params.set('offset', String(offset))
  const d = await safeJson(`${API_BASE}/usage/records?${params.toString()}`)
  return d?.code === 0 ? d.data : { items: [], total: 0, counts: {} }
}

export async function getUsageRecord(recordId) {
  const d = await safeJson(`${API_BASE}/usage/records/${recordId}`)
  return d?.code === 0 ? d.data : null
}

export async function deleteUsageRecord(recordId) {
  const d = await del(`/usage/records/${recordId}`)
  return d?.code === 0
}

export {
  recipeListHtml, orderResultHtml, labelResultHtml, boxResultHtml, rzFoodsHtml, rzSummaryHtml,
} from './result-html'

