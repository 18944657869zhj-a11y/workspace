export const DISCLAIMER =
  '分析结果声明：以上分析结果均为AI分析返回结果，仅供参考，不具有营养学诊断、建议或处方意义。<br><br>AI训练和参考数据均基于：中国营养学会《中国居民膳食指南(2022)》《中国居民膳食营养素参考摄入量(2023)》、中国疾控中心营养与健康所《中国食物成分表》、国家卫健委食养指南、GB28050、USDA FoodData 等。'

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
