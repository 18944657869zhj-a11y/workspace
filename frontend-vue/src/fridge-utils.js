export const STATE_LABEL = {
  expired: '已过期',
  expiring: '临期',
  soon: '即将到期',
  fresh: '新鲜',
  unknown: '未设置',
}

// 冰箱分类唯一字典：与后端 app/domain/fridge.py 保持一致
export const LEFTOVER_CATEGORY = '剩菜'
export const DEFAULT_CATEGORY = '其他'
export const FRIDGE_CATEGORIES = ['谷薯', '蔬果', '肉蛋', '豆奶', LEFTOVER_CATEGORY, DEFAULT_CATEGORY]
// 普通食材可选分类（剩菜由 item_type=leftover 单独表达）
export const INGREDIENT_CATEGORIES = FRIDGE_CATEGORIES.filter((c) => c !== LEFTOVER_CATEGORY)
export const DEFAULT_LOCATION = '冷藏'
export const INGREDIENT_LOCATIONS = ['冷藏', '冷冻', '常温']


export function normalizeCategory(category, itemType = 'ingredient') {
  if (itemType === 'leftover') return LEFTOVER_CATEGORY
  const raw = String(category ?? '').trim()
  if (raw === '蔬菜' || raw === '水果') return '蔬果'
  return INGREDIENT_CATEGORIES.includes(raw) ? raw : DEFAULT_CATEGORY
}


export function toDraftItem(item = {}, { defaultProductionDate = '' } = {}) {
  const itemType = item.item_type === 'leftover' ? 'leftover' : 'ingredient'
  const hasProdDate = Object.prototype.hasOwnProperty.call(item, 'production_date')
  const shelf = item.shelf_life_days
  return {
    id: item.id ?? null,
    added_at: item.added_at ?? '',
    name: String(item.name ?? ''),
    alias: String(item.alias ?? ''),
    item_type: itemType,
    category: normalizeCategory(item.category, itemType),
    quantity: String(item.quantity ?? '1 份'),
    location: INGREDIENT_LOCATIONS.includes(item.location) ? item.location : DEFAULT_LOCATION,
    production_date: hasProdDate ? String(item.production_date ?? '') : defaultProductionDate,
    shelf_life_days: shelf === null || shelf === undefined || shelf === '' ? '' : Number(shelf),
    expiry_date: String(item.expiry_date ?? ''),
    note: String(item.note ?? ''),
    estimated_fields: Array.isArray(item.estimated_fields) ? [...item.estimated_fields] : [],
  }
}


export function filterFridgeItems(items, filters) {
  const kw = (filters.search || '').trim().toLowerCase()
  return items.filter((item) => {
    const category = normalizeCategory(item.category, item.item_type)
    const searchable = [item.name, item.alias, item.quantity, item.location, category, item.note]
      .filter(Boolean).join(' ').toLowerCase()
    return (!kw || searchable.includes(kw))
      && (!filters.category || category === filters.category)
      && (!filters.location || item.location === filters.location)
      && (!filters.expiry || item.state === filters.expiry)
  })
}


export function toggleAllFridgeItems(checked, visibleItems) {
  const visibleIds = visibleItems.map((item) => item.id)
  const allChecked = visibleIds.length > 0 && visibleIds.every((id) => checked.includes(id))
  return allChecked
    ? checked.filter((id) => !visibleIds.includes(id))
    : [...new Set([...checked, ...visibleIds])]
}


export function partitionPrepItems(items) {
  const eligible = []
  const excluded = []
  for (const item of items) {
    if (item.state === 'expired') excluded.push({ ...item, reason: '已过期，不能备菜' })
    else if (item.item_type === 'leftover') excluded.push({ ...item, reason: '剩菜不进入普通备菜' })
    else eligible.push(item)
  }
  return { eligible, excluded }
}


export function expiryText(item) {
  if (item.state === 'unknown' || item.days_left == null) return '未设置保质期'
  if (item.days_left < 0) return `已过期 ${Math.abs(item.days_left)} 天`
  if (item.days_left === 0) return '今天到期'
  return `${STATE_LABEL[item.state] || '新鲜'} · 剩 ${item.days_left} 天`
}


export function validateShelfLifeDays(value) {
  if (value === null || value === undefined || value === '') return true
  const num = Number(value)
  return Number.isInteger(num) && num >= 1 && num <= 3650
}


export function toFridgePayload(item) {
  const text = (value) => String(value ?? '').trim()
  const rawShelf = item.shelf_life_days
  const shelfLife = rawShelf === null || rawShelf === undefined || rawShelf === '' ? null : Number(rawShelf)
  const itemType = item.item_type === 'leftover' ? 'leftover' : 'ingredient'
  return {
    name: text(item.name),
    quantity: text(item.quantity) || '1 份',
    location: INGREDIENT_LOCATIONS.includes(item.location) ? item.location : DEFAULT_LOCATION,
    category: normalizeCategory(item.category, itemType),
    item_type: itemType,
    alias: text(item.alias) || null,
    note: text(item.note) || null,
    production_date: item.production_date || null,
    shelf_life_days: shelfLife && Number.isInteger(shelfLife) && shelfLife >= 1 && shelfLife <= 3650 ? shelfLife : null,
    expiry_date: item.expiry_date || null,
  }
}


export function findDuplicateItem(payload, existingItems, excludeId = null) {
  const name = String(payload.name ?? '').trim().toLowerCase()
  if (!name) return null
  const expiry = payload.expiry_date || null
  return existingItems.find((item) => (
    item.id !== excludeId
    && String(item.name ?? '').trim().toLowerCase() === name
    && item.location === payload.location
    && (item.expiry_date || null) === expiry
  )) || null
}


export function mergeQuantityText(existingQty, incomingQty) {
  const a = String(existingQty ?? '').trim() || '1 份'
  const b = String(incomingQty ?? '').trim() || '1 份'
  const pattern = /^(\d+(?:\.\d+)?)\s*([^\d\s]*)$/
  const ma = a.match(pattern)
  const mb = b.match(pattern)
  if (ma && mb && ma[2] === mb[2]) {
    const sum = Number((Number(ma[1]) + Number(mb[1])).toFixed(2))
    const gap = a.includes(' ') && ma[2] ? ' ' : ''
    return `${sum}${gap}${ma[2]}`.slice(0, 30)
  }
  return `${a} + ${b}`.slice(0, 30)
}
