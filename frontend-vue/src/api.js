import { store } from './store'

export const API_BASE = 'http://127.0.0.1:8000/api'

export const post = (path, body) =>
  fetch(API_BASE + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  }).then((r) => r.json())

export const DISCLAIMER =
  '分析结果声明：以上分析结果均为AI分析返回结果，仅供参考，不具有营养学诊断、建议或处方意义。<br><br>AI训练和参考数据均基于：中国营养学会《中国居民膳食指南(2022)》《中国居民膳食营养素参考摄入量(2023)》、中国疾控中心营养与健康所《中国食物成分表》、国家卫健委食养指南、GB28050、USDA FoodData 等。'

// ==================== mock 数据 ====================
export function mockSummary() {
  return {
    actual: { calories: 414, protein_g: 17.9, fat_g: 18.4, carbs_g: 47, fiber_g: 2.4 },
    target: { calories: 2000, protein_g: 60, fat_g: 50, carbs_g: 280, fiber_g: 25 },
    achievement: { calories: 21, protein_g: 30, fat_g: 37, carbs_g: 17, fiber_g: 10 },
    balance_score: 6.5,
    happiness_index: 8.0,
    ingredient_variety: { current: 3, target: 12, percent: 25 },
  }
}

export function mockMeals() {
  return {
    meals: [
      {
        meal_id: 2001,
        meal_type: 'lunch',
        source: 'recognition',
        items: [
          { name: '番茄炒蛋', category: '蔬果', weight_g: 200, calories: 240, protein_g: 14, fat_g: 18, carbs_g: 8, fiber_g: 2 },
          { name: '米饭', category: '谷薯', weight_g: 150, calories: 174, protein_g: 3.9, fat_g: 0.4, carbs_g: 39, fiber_g: 0.4 },
        ],
      },
    ],
  }
}

export function mockRecognize() {
  return {
    balance_score: 8.5,
    happiness_index: 9.0,
    comment: '这一餐蛋白质充足，搭配了主食和蔬菜，营养均衡。蔬菜可以再加一份更佳。',
    foods: [
      { name: '番茄炒蛋', category: '蔬果', weight_g: 200, confidence: 0.92, nutrition: { calories: 240, protein_g: 14, fat_g: 18, carbs_g: 8, fiber_g: 2 } },
      { name: '米饭', category: '谷薯', weight_g: 150, confidence: 0.95, nutrition: { calories: 174, protein_g: 3.9, fat_g: 0.4, carbs_g: 39, fiber_g: 0.4 } },
    ],
    summary: { calories: 414, protein_g: 17.9, fat_g: 18.4, carbs_g: 47, fiber_g: 2.4 },
  }
}

// ==================== 首页数据 ====================
export async function loadHome() {
  try {
    const [summary, meals] = await Promise.all([
      fetch(`${API_BASE}/nutrition/summary`).then((r) => r.json()).then((d) => d.data),
      fetch(`${API_BASE}/meals/today`).then((r) => r.json()).then((d) => d.data),
    ])
    store.summary = summary
    store.meals = meals.meals || []
  } catch {
    store.summary = mockSummary()
    store.meals = mockMeals().meals || []
  }
}

// ==================== 识图 ====================
export async function recognize(file) {
  try {
    const fd = new FormData()
    fd.append('image', file)
    fd.append('meal_type', 'lunch')
    const r = await fetch(`${API_BASE}/recognize/food`, { method: 'POST', body: fd })
    const d = await r.json()
    if (d.code !== 0) throw new Error(d.message)
    return d.data
  } catch {
    await new Promise((r) => setTimeout(r, 1000))
    return mockRecognize()
  }
}

export async function saveMeal(rec) {
  try {
    const r = await fetch(`${API_BASE}/meals`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        meal_date: new Date().toISOString().slice(0, 10),
        meal_type: 'lunch',
        source: 'recognition',
        items: rec.foods.filter((f) => f.nutrition).map((f) => ({
          name: f.name, category: f.category, weight_g: f.weight_g,
          calories: f.nutrition.calories, protein_g: f.nutrition.protein_g,
          fat_g: f.nutrition.fat_g, carbs_g: f.nutrition.carbs_g, fiber_g: f.nutrition.fiber_g,
        })),
      }),
    }).then((r) => r.json())
    if (r.code !== 0) throw new Error(r.message)
    await loadHome()
  } catch {
    // 后端未就绪时仍本地追加，保证流程可演示
    store.meals.push({
      meal_type: 'lunch',
      items: rec.foods.map((f) => ({ name: f.name, category: f.category, ...(f.nutrition || {}) })),
    })
  }
}

// ==================== 四季折线图 ====================
export function trendSvgHtml() {
  const days = 7
  const happy = [30, 45, 40, 60, 55, 70, 65]
  const balance = [40, 50, 45, 55, 65, 60, 75]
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

// ==================== 冰箱 ====================
export async function loadFridge() {
  try {
    const d = await fetch(`${API_BASE}/fridge/ingredients`).then((r) => r.json())
    return d.data
  } catch {
    return { items: [], counts: {} }
  }
}

export async function deleteFridgeItem(id) {
  try {
    await fetch(`${API_BASE}/fridge/ingredients/${id}`, { method: 'DELETE' })
  } catch {
    /* 后端未就绪时忽略错误 */
  }
}

// ==================== 动态结果 HTML 生成（供组件 v-html 渲染，与原版逐字一致） ====================
export function recipeListHtml(data) {
  const list = data.recipes || []
  return (
    (list.length ? '' : `<div class="f-empty">${data.tip || '暂无菜谱'}</div>`) +
    (data.tip && list.length ? `<div class="recipe-tip">💡 ${data.tip}</div>` : '') +
    list
      .map(
        (r) => `
      <div class="recipe-card">
        <div class="recipe-name">${r.name}</div>
        <div class="recipe-meta">🔥 ${r.calories} kcal · ⏱ ${r.time_min} 分钟 · ${r.difficulty || ''}</div>
        <div class="recipe-ing">🧺 ${(r.ingredients || []).map((i) => `${i.name} ${i.amount}`).join('、')}</div>
        <ol class="recipe-steps">${(r.steps || []).map((s) => `<li>${s}</li>`).join('')}</ol>
      </div>`
      )
      .join('')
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
      .map(
        (x) =>
          `<div class="recipe-card"><div class="recipe-name">${x.name}</div><div class="recipe-ing">食材：${(x.ingredients || []).map((i) => `${i.name} ${i.amount}`).join('、')}</div><ol class="recipe-steps">${(x.steps || []).map((s) => `<li>${s}</li>`).join('')}</ol></div>`
      )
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
        <div><div class="rz-food-name">${f.name}</div><div class="rz-food-sub">${f.category || '未匹配'} · ${f.weight_g}g${f.confidence ? ` · 置信 ${Math.round(f.confidence * 100)}%` : ''}</div></div>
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
