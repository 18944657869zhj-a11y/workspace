import test from 'node:test'
import assert from 'node:assert/strict'

import {
  expiryText,
  filterFridgeItems,
  findDuplicateItem,
  mergeQuantityText,
  normalizeCategory,
  partitionPrepItems,
  toDraftItem,
  toFridgePayload,
  toggleAllFridgeItems,
  validateShelfLifeDays,
} from '../src/fridge-utils.js'


test('搜索和三个筛选条件叠加生效', () => {
  const items = [
    { id: 1, name: '番茄', category: '蔬果', location: '冷藏', state: 'fresh', alias: '西红柿' },
    { id: 2, name: '鸡蛋', category: '肉蛋', location: '冷藏', state: 'expiring' },
    { id: 3, name: '隔夜咖喱', category: '剩菜', location: '冷藏', state: 'soon' },
  ]
  const filters = { search: '西红', category: '蔬果', location: '冷藏', expiry: 'fresh' }

  assert.deepEqual(filterFridgeItems(items, filters).map((item) => item.id), [1])
  assert.deepEqual(filterFridgeItems(items, { ...filters, search: '', category: '剩菜' }), [])
})


test('全选当前结果不会清除其他筛选下已选物品', () => {
  const visible = [{ id: 2 }, { id: 3 }]
  assert.deepEqual(toggleAllFridgeItems([1], visible), [1, 2, 3])
  assert.deepEqual(toggleAllFridgeItems([1, 2, 3], visible), [1])
})


test('备菜只保留未过期的普通食材', () => {
  const result = partitionPrepItems([
    { id: 1, name: '番茄', item_type: 'ingredient', state: 'fresh' },
    { id: 2, name: '隔夜咖喱', item_type: 'leftover', state: 'fresh' },
    { id: 3, name: '鸡蛋', item_type: 'ingredient', state: 'expired' },
  ])

  assert.deepEqual(result.eligible.map((item) => item.id), [1])
  assert.deepEqual(result.excluded.map((item) => [item.id, item.reason]), [
    [2, '剩菜不进入普通备菜'],
    [3, '已过期，不能备菜'],
  ])
})


test('保质期为空、当天和过期均显示明确文案', () => {
  assert.equal(expiryText({ state: 'unknown', days_left: null }), '未设置保质期')
  assert.equal(expiryText({ state: 'fresh', days_left: 0 }), '今天到期')
  assert.equal(expiryText({ state: 'expired', days_left: -2 }), '已过期 2 天')
})


test('提交字段保留数量和备注且不携带AI草稿标记', () => {
  const payload = toFridgePayload({
    name: ' 隔夜咖喱 ',
    quantity: '1盒',
    note: '晚餐剩余',
    item_type: 'leftover',
    category: '其他',
    location: '冷藏',
    expiry_date: '',
    production_date: '2026-12-17',
    shelf_life_days: '',
    alias: '',
    estimated_fields: ['location'],
  })

  assert.equal(payload.name, '隔夜咖喱')
  assert.equal(payload.quantity, '1盒')
  assert.equal(payload.note, '晚餐剩余')
  assert.equal(payload.category, '剩菜')
  assert.equal(payload.expiry_date, null)
  assert.equal('estimated_fields' in payload, false)
})


test('toDraftItem 可安全克隆 Proxy 且规范化空字段与旧分类', () => {
  const source = new Proxy({
    id: 7,
    name: '青菜',
    quantity: '1把',
    location: '冷藏',
    category: '蔬菜',
    item_type: 'ingredient',
    alias: null,
    note: null,
    production_date: null,
    shelf_life_days: null,
    expiry_date: null,
    added_at: '2026-12-17',
    estimated_fields: ['location'],
  }, {})

  const draft = toDraftItem(source)

  assert.equal(draft.id, 7)
  assert.equal(draft.category, '蔬果')
  assert.equal(draft.alias, '')
  assert.equal(draft.note, '')
  assert.equal(draft.production_date, '')
  assert.equal(draft.shelf_life_days, '')
  assert.equal(draft.expiry_date, '')
  assert.deepEqual(draft.estimated_fields, ['location'])
  assert.notEqual(draft.estimated_fields, source.estimated_fields)
})


test('分类规范化与保质天数校验覆盖边界情况', () => {
  assert.equal(normalizeCategory('水果', 'ingredient'), '蔬果')
  assert.equal(normalizeCategory('蔬菜', 'ingredient'), '蔬果')
  assert.equal(normalizeCategory('未知分类', 'ingredient'), '其他')
  assert.equal(normalizeCategory('蔬果', 'leftover'), '剩菜')

  assert.equal(validateShelfLifeDays(''), true)
  assert.equal(validateShelfLifeDays(null), true)
  assert.equal(validateShelfLifeDays(7), true)
  assert.equal(validateShelfLifeDays(0), false)
  assert.equal(validateShelfLifeDays(3.5), false)
  assert.equal(validateShelfLifeDays(4000), false)
})


test('同名同位置同到期日重复检测与数量合并', () => {
  const existing = [
    { id: 1, name: '番茄', location: '冷藏', expiry_date: '2026-12-20', quantity: '2个' },
    { id: 2, name: '鸡蛋', location: '冷藏', expiry_date: null, quantity: '1 盒' },
  ]

  assert.equal(
    findDuplicateItem({ name: ' 番茄 ', location: '冷藏', expiry_date: '2026-12-20' }, existing)?.id,
    1,
  )
  assert.equal(
    findDuplicateItem({ name: '番茄', location: '冷冻', expiry_date: '2026-12-20' }, existing),
    null,
  )
  assert.equal(
    findDuplicateItem({ name: '番茄', location: '冷藏', expiry_date: '2026-12-20' }, existing, 1),
    null,
  )

  assert.equal(mergeQuantityText('2个', '3个'), '5个')
  assert.equal(mergeQuantityText('1 份', '2 份'), '3 份')
  assert.equal(mergeQuantityText('500g', '1盒'), '500g + 1盒')
})