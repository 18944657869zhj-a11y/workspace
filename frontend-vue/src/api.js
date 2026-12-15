import { clearAuth, setAuth, store } from './store'

export const API_BASE = import.meta.env.VITE_API_BASE || '/api'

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

export const DISCLAIMER =
  '分析结果声明：以上分析结果均为AI分析返回结果，仅供参考，不具有营养学诊断、建议或处方意义。<br><br>AI训练和参考数据均基于：中国营养学会《中国居民膳食指南(2022)》《中国居民膳食营养素参考摄入量(2023)》、中国疾控中心营养与健康所《中国食物成分表》、国家卫健委食养指南、GB28050、USDA FoodData 等。'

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

export async function replacePlanItem(itemId, reason = '换个口味') {
  return post(`/meal-plan/items/${itemId}/replace`, { reason })
}

// 今日建议：当天摄入对照目标 + 膳食指南检索生成。失败返回 { offline, message }，由调用方降级
export async function loadAdvice() {
  const d = await safeJson(`${API_BASE}/nutrition/advice`)
  return d?.code === 0 ? d.data : { offline: true, message: d?.message || '建议服务暂不可用' }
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
    const res = await fetch(`${API_BASE}${path}`, { method: 'POST', body, headers })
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
        if (line) onEvent(JSON.parse(line.slice(6)))
        cut = buffer.indexOf('\n\n')
      }
    }
    return true
  } catch {
    return false
  }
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

// ==================== 食韵周历 ====================
export function weekDays() {
  const today = new Date()
  const monday = new Date(today)
  monday.setDate(today.getDate() - today.getDay())
  const wds = ['日', '一', '二', '三', '四', '五', '六']
  return wds.map((wd, i) => {
    const d = new Date(monday)
    d.setDate(monday.getDate() + i)
    return { wd, num: d.getDate(), selected: d.toDateString() === today.toDateString() }
  })
}

// ==================== 营养知识问答（RAG） ====================
// 成功返回 { answer, sources }；失败返回 { offline: true, message }，由调用方提示
export async function askKnowledge(question, topK = 4) {
  const d = await post('/knowledge/ask', { question, top_k: topK })
  if (d?.code === 0) return d.data
  return { offline: true, message: d?.message || '问答服务暂不可用' }
}

// ==================== 冰箱 ====================
export async function loadFridge() {
  const d = await safeJson(`${API_BASE}/fridge/ingredients`)
  return d?.code === 0 ? d.data : { items: [], counts: {} }
}

export const deleteFridgeItem = (id) =>
  safeJson(`${API_BASE}/fridge/ingredients/${id}`, { method: 'DELETE' })

// ==================== 动态结果 HTML 生成（供组件 v-html 渲染，与原版逐字一致） ====================
// 菜谱卡片：备菜单（带热量/耗时）与出菜单（只列食材）共用
const recipeCardHtml = (r, withMeta) =>
  `<div class="recipe-card"><div class="recipe-name">${r.name}</div>` +
  (withMeta ? `<div class="recipe-meta">🔥 ${r.calories} kcal · ⏱ ${r.time_min} 分钟 · ${r.difficulty || ''}</div>` : '') +
  `<div class="recipe-ing">${withMeta ? '🧺' : '食材：'} ${(r.ingredients || []).map((i) => `${i.name} ${i.amount}`).join('、')}</div>` +
  `<ol class="recipe-steps">${(r.steps || []).map((s) => `<li>${s}</li>`).join('')}</ol></div>`

export function recipeListHtml(data) {
  const list = data.recipes || []
  return (
    (list.length ? '' : `<div class="f-empty">${data.tip || '暂无菜谱'}</div>`) +
    (data.tip && list.length ? `<div class="recipe-tip">💡 ${data.tip}</div>` : '') +
    list.map((r) => recipeCardHtml(r, true)).join('')
  )
}

export function eatResultHtml(r, meal) {
  return (
    `<div style="font-size:14px;line-height:1.9">推荐配餐：<br>餐次：${meal}<br>` +
    `    一句固定文案："以下是推荐的居家菜品，可通过【任意门】按钮复制名称，前往各平台App观看视频或图文做法，也可以点外卖、下馆子哦。"` +
    (r.recipes || []).map((x, i) => `<br>菜品${i + 1}：<b>${x.name}</b><br>做法及耗时：${(x.steps || []).join('；')}；总耗时${x.time_min || 20}分钟`).join('') +
    `    <br><br>推荐理由：搭配富含优质蛋白与蔬菜，助力膳食均衡，增强身体抵抗力。` +
    `    <br><br>推荐馆子/外卖：鲁菜馆（鲁菜）、日式料理店（日料）、清真轻食馆（轻食）` +
    `    </div><div class="rz-actions" style="margin-top:20px"><button class="btn btn-dark half">分享到微信</button><button class="btn btn-primary half">回到首页</button></div>` +
    `    <div class="disclaimer">本次结果已保存，可前往「我的 → 功能使用记录」再次查看<br><br>${DISCLAIMER}</div>`
  )
}

export function orderResultHtml(d) {
  return (
    `<div class="card-title" style="margin-top:14px">点菜评估</div>` +
    (d.data.dishes || [])
      .map((x) => `<div class="risk-row"><span class="risk-level ${x.recommend ? '低' : '高'}">${x.recommend ? '推荐' : '少点'}</span><span><b>${x.name}</b> ${x.reason || ''}</span></div>`)
      .join('') +
    `<div class="recipe-tip">💡 ${d.data.pairing || ''}</div><div class="disclaimer">${DISCLAIMER}</div>`
  )
}

export function labelResultHtml(r) {
  return (
    `<div class="label-verdict"><span class="lv-badge ${r.verdict || '谨慎'}">${r.verdict || '解读完成'}</span><span class="label-score">安全评分 ${r.score ?? '-'}/10</span></div>` +
    (r.risks || []).map((x) => `<div class="risk-row"><span class="risk-level ${x.level}">${x.level}</span><span><b>${x.name}</b>：${x.reason}</span></div>`).join('') +
    (r.good_points?.length ? `<div class="label-section"><b>✅ 亮点</b>：${r.good_points.join('；')}</div>` : '') +
    `<div class="label-section"><b>📝 总结</b>：${r.summary || ''}</div><div class="recipe-tip">💡 ${r.advice || ''}</div><div class="disclaimer">${DISCLAIMER}</div>`
  )
}

export function cookResultHtml(r, people) {
  return (
    `<div style="font-size:14px;line-height:1.9">大厨甄选心得：用现有食材，搭配鲁菜鲜咸口，给${people}准备的一餐。<br>` +
    `    已用食材统计：本套菜品共使用了你提供的食材<br>估计总成本：约65元<br>建议加购食材：大米、青椒、土豆、大葱、生姜、生抽、盐<br>` +
    `    以下菜品建议制作顺序：先焖米饭，再准备配菜。<br>估计总时长：约45分钟</div>` +
    (r.recipes || [])
      .map((x) => recipeCardHtml(x, false))
      .join('') +
    `<div class="rz-actions"><button class="btn btn-dark half">分享到微信</button><button class="btn btn-primary half">回到首页</button></div><div class="disclaimer">${DISCLAIMER}</div>`
  )
}

export function boxResultHtml(mood) {
  return (
    `<div style="font-size:14px;line-height:1.9">` +
    `    心情食话：今日${mood}，就用咸鲜喷香的好饭配爽朗心情。<br>` +
    `    星座食话：今日星象不明，但胃口有数，吃点扎实劲的咸鲜口。<br>` +
    `    生肖食话：生肖属猴，今日宜沾暖黄亮色吃食。<br>` +
    `    性格食话：人格未填，先按通用快乐学开方。<br><br>` +
    `    今日禁忌食材：冰饮<br><br>` +
    `    真命天菜，选你所爱：<br>${['清鲁味酱烧牛肉饭', '清炒时蔬', '清真羊汤', '三文鱼刺身', '苹果片', '大麦茶'].map((x, i) => `菜品${i + 1}：${x}`).join('<br>')}<br><br>` +
    `    抽象大食话：四路食话凑出咸鲜暖香的路子，选了鲁味主菜配米饭，刚好贴合${mood}的心情。<br>` +
    `    以上分析肯定含有非科学甚至伪科学的抽象成分，请留意甄别和选择采纳。大象无形，小抽怡情~（AI生成）` +
    `    </div><div class="rz-actions" style="margin-top:20px"><button class="btn btn-dark half">分享到微信</button><button class="btn btn-primary half">回到首页</button></div><div class="disclaimer">${DISCLAIMER}</div>`
  )
}

export function rzFoodsHtml(result) {
  return (
    '<div class="card-title">食物信息</div>' +
    result.foods
      .map(
        (f) => `
      <div class="rz-food-item">
        <div><div class="rz-food-name">${f.name}</div><div class="rz-food-sub">${f.note ? f.note + ' · ' : ''}${f.category || '未匹配'} · ${f.weight_g}g${f.confidence && f.confidence < 1 ? ` · 置信 ${Math.round(f.confidence * 100)}%` : ''}</div></div>
        <b>${f.nutrition ? f.nutrition.calories + ' kcal' : '待换算'}</b>
      </div>`
      )
      .join('')
  )
}

export function rzSummaryHtml(result) {
  const s = result.summary || {}
  return (
    '<div class="card-title">主要营养</div>' +
    `<div class="rz-summary-row"><span>🐟 蛋白质</span><b>${s.protein_g ?? '-'} g</b></div>` +
    `<div class="rz-summary-row"><span>🥬 膳食纤维</span><b>${s.fiber_g ?? '-'} g</b></div>` +
    `<div class="rz-summary-row"><span>🍞 碳水化合物</span><b>${s.carbs_g ?? '-'} g</b></div>` +
    `<div class="rz-summary-row"><span>🧀 脂肪</span><b>${s.fat_g ?? '-'} g</b></div>` +
    `<div class="rz-summary-row"><span>🔥 热量</span><b>${s.calories ?? '-'} kcal</b></div>`
  )
}
