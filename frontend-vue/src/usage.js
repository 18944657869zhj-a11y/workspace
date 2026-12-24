import { post } from './api'
import { store } from './store'

// 功能标识 → 展示名称与图标；与后端 FEATURE_NAMES 保持一致
export const USAGE_FEATURES = {
  meal_recognize: { name: '拍照识餐', icon: '📷' },
  label_check: { name: '食查查', icon: '🔬' },
  what_to_eat: { name: '吃什么呢', icon: '🍽️' },
  cook_assistant: { name: '烹饪助手', icon: '👨‍🍳' },
  blind_box: { name: '抽卡盲盒', icon: '🎁' },
  fridge: { name: '冰箱管家', icon: '🧊' },
  meal_plan: { name: '膳食方案', icon: '🥗' },
  weekly_report: { name: '营养周报', icon: '📊' },
  assistant: { name: '健康助手', icon: '💬' },
}

export const featureMeta = (key) =>
  USAGE_FEATURES[key] || { name: key || '其他', icon: '🧾' }

// 记录一次功能使用及其生成结果：失败静默，不影响主流程体验
export async function recordUsage(featureKey, { title = '', summary = '', payload = {} } = {}) {
  if (!store.token) return null
  const meta = featureMeta(featureKey)
  const body = {
    feature_key: featureKey,
    feature_name: meta.name,
    title: String(title || '').slice(0, 120),
    summary: String(summary || '').slice(0, 500),
    payload: payload || {},
  }
  return post('/usage/records', body)
}

// 本地友好时间：YYYY-MM-DD HH:mm；解析失败时原样返回
export function formatUsageTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso)
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

// 按天分组用的日期键（本地时区）
export function usageDayKey(iso) {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleDateString('sv-SE')
}

export function usageDayLabel(dayKey) {
  if (!dayKey) return '更早'
  const today = new Date().toLocaleDateString('sv-SE')
  const y = new Date()
  y.setDate(y.getDate() - 1)
  const yesterday = y.toLocaleDateString('sv-SE')
  if (dayKey === today) return '今天'
  if (dayKey === yesterday) return '昨天'
  const [yy, mm, dd] = dayKey.split('-')
  return `${yy}年${Number(mm)}月${Number(dd)}日`
}
