<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { store, closeOverlay, MEAL_LABEL } from '../../store'
import {
  analyzeManual,
  createAssistantSession,
  adoptMemory,
  createMemory,
  deleteAssistantSession,
  deleteMemory,
  observeMemory,
  listAssistantSessions,
  loadAssistantHistory,
  loadAssistantPending,
  loadFridge,
  loadHome,
  loadLatestPlan,
  loadMemories,
  loadProfile,
  resumeAssistant,
  streamAssistant,
  updateMemory,
} from '../../api'
import { DEFAULT_CATEGORY, FRIDGE_CATEGORIES, LEFTOVER_CATEGORY, normalizeCategory } from '../../fridge-utils'
import { recordUsage } from '../../usage'
import { toast } from '../../ui'
import AssistantMarkdown from './AssistantMarkdown.vue'

const PLACEHOLDER = '比如：每天吃多少盐？冰箱有什么快过期？'
const PRESETS = ['每天吃多少盐合适？', '冰箱里有什么临期的？', '孩子早餐怎么搭配？']
const WELCOME = { role: 'bot', text: '你好，我是青小橙。想了解什么，直接问我就行。' }
const ACTION_LABEL = {
  patch_profile: '修改健康档案',
  add_fridge_item: '向冰箱添加食材',
  update_fridge_item: '更新冰箱食材',
  delete_fridge_item: '删除冰箱食材',
  log_meal: '记录一餐',
  clone_meal: '复刻一餐',
  delete_meal: '删除一餐',
  save_meal_plan: '保存膳食方案',
  apply_replace_plan_item: '替换方案中的一餐',
  save_weekly_report: '保存营养周报',
  manage_memory: '确认记住这条信息',
}
const PROFILE_FIELDS = [
  { key: 'nickname', label: '昵称' },
  { key: 'gender', label: '性别', type: 'select', options: [{ v: 'female', t: '女' }, { v: 'male', t: '男' }] },
  { key: 'age', label: '年龄', type: 'number' },
  { key: 'height_cm', label: '身高(cm)', type: 'number' },
  { key: 'weight_kg', label: '体重(kg)', type: 'number' },
  {
    key: 'activity_level',
    label: '活动强度',
    type: 'select',
    options: [
      { v: 'sedentary', t: '久坐少动' },
      { v: 'light', t: '轻度活动' },
      { v: 'moderate', t: '中度活动' },
      { v: 'active', t: '高强度运动' },
    ],
  },
  {
    key: 'goal',
    label: '饮食目标',
    type: 'select',
    options: [
      { v: 'balanced', t: '均衡膳食' },
      { v: 'fat_loss', t: '科学减脂' },
      { v: 'sugar_control', t: '控糖稳糖' },
      { v: 'three_highs', t: '三高管理' },
      { v: 'pregnancy', t: '备孕/孕期营养' },
    ],
  },
]
const LIST_FIELDS = [
  { key: 'allergens', label: '过敏原' },
  { key: 'avoid_foods', label: '忌口' },
  { key: 'preferences', label: '口味偏好' },
  { key: 'allergens_add', label: '新增过敏原' },
  { key: 'allergens_remove', label: '去掉过敏原' },
  { key: 'avoid_foods_add', label: '新增忌口' },
  { key: 'avoid_foods_remove', label: '去掉忌口' },
  { key: 'preferences_add', label: '新增口味' },
  { key: 'preferences_remove', label: '去掉口味' },
]

const messages = ref([])
const question = ref('')
const loading = ref(false)
const scroller = ref(null)
const sessions = ref([])
const sessionId = ref('')
const pendingHitl = ref(null)
const hitlDrafts = ref([])
const historyOpen = ref(false)
const memoryOpen = ref(false)
const memoryCenter = ref({ safety: [], taste: [], candidates: [], body: {}, candidate_count: 0 })
const memContent = ref('')
const memSaving = ref(false)
const editingId = ref(null)
const pendingMemoryConfirm = ref(null)
const GOAL_LABEL = {
  balanced: '均衡饮食',
  fat_loss: '科学减脂',
  sugar_control: '控糖稳糖',
  three_highs: '三高管理',
  pregnancy: '备孕/孕期营养',
}
const ACTIVITY_LABEL = { sedentary: '久坐少动', light: '轻度', moderate: '中度', active: '高强度' }

const sidKey = () => `ssj_asst_sid_${store.user?.id || 'anon'}`
const waitingConfirm = computed(() => !!pendingHitl.value)
const sendLocked = computed(() => loading.value || waitingConfirm.value)
const pendingBlocked = computed(() => (pendingHitl.value?.action_requests || []).some((req) => req.missing_target))
// 记餐卡把 AI 生成的食材删空后不允许确认，避免提交空的一餐
const mealDraftEmpty = computed(() =>
  (pendingHitl.value?.action_requests || []).some((req, i) => {
    if (req.name !== 'log_meal') return false
    const foods = hitlDrafts.value[i]?.foods || []
    return !foods.some((f) => String(f.name || '').trim())
  })
)
const confirmDisabled = computed(() => loading.value || pendingBlocked.value || mealDraftEmpty.value)
const missingHint = (req) => {
  if (req.name === 'add_fridge_item') return '还没有要添加的食材名称，请取消后重新说明。'
  if (req.name === 'update_fridge_item' || req.name === 'delete_fridge_item') return '没有找到对应食材，请取消后重新说明。'
  if (req.name === 'clone_meal' || req.name === 'delete_meal') return '没有找到对应餐次，请取消后重新说明。'
  if (req.name === 'log_meal') return '这餐还没有可确认的菜品。'
  if (req.name === 'save_meal_plan') return '当前没有可保存的方案草稿。'
  if (req.name === 'apply_replace_plan_item') return '没有找到要替换的那一餐，或替换草稿不完整。'
  return '这项修改信息不完整，请取消后重试。'
}

const scrollToEnd = async () => {
  await nextTick()
  if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight
}

const toUiMessages = (rows) => {
  const out = [WELCOME]
  for (const m of rows || []) {
    out.push({
      role: m.role === 'user' ? 'user' : 'bot',
      text: m.content || '',
      sources: m.sources || [],
    })
  }
  return out
}

const clone = (value) => JSON.parse(JSON.stringify(value ?? {}))
const listText = (value) => (Array.isArray(value) ? value.join('、') : String(value || ''))
const splitList = (text) => String(text || '').split(/[、,，]/).map((s) => s.trim()).filter(Boolean)

const parseFoods = (foods) => {
  if (Array.isArray(foods)) return foods
  if (typeof foods === 'string') {
    try { return JSON.parse(foods) } catch { return [] }
  }
  return []
}

const qtyOf = (value) => {
  const n = parseInt(String(value ?? '').replace(/[^\d]/g, ''), 10)
  return Number.isFinite(n) && n > 0 ? n : 1
}

const bumpQty = (ri, delta) => {
  const draft = hitlDrafts.value[ri]
  if (!draft) return
  draft.quantity = Math.max(1, qtyOf(draft.quantity) + delta)
}

const makeDraft = (req) => {
  const args = clone(req.args || {})
  if (req.name === 'add_fridge_item') {
    args.name = args.name || ''
    args.quantity = qtyOf(args.quantity)
    args.location = args.location || '冷藏'
    args.item_type = 'ingredient'
    args.category = normalizeCategory(args.category, 'ingredient')
    args.expiry_date = args.expiry_date || ''
  }
  if (req.name === 'log_meal') {
    args.foods = parseFoods(args.foods).map((f) => ({ name: f.name || '', weight_g: f.weight_g ?? '' }))
    args.meal_type = args.meal_type || 'lunch'
  }
  if (req.name === 'patch_profile') {
    for (const field of [...PROFILE_FIELDS, ...LIST_FIELDS]) {
      if (args[field.key] == null) delete args[field.key]
    }
    for (const field of LIST_FIELDS) {
      if (args[field.key] != null) args[`${field.key}Text`] = listText(args[field.key])
    }
  }
  if (req.name === 'update_fridge_item') {
    const current = req.current || {}
    const itemType = current.item_type === 'leftover' ? 'leftover' : 'ingredient'
    args.item_type = itemType
    args.name = args.name || current.name || ''
    args.quantity = qtyOf(args.quantity || current.quantity)
    args.location = args.location || current.location || '冷藏'
    // 分类与冰箱管家共用同一套字典；选到「剩菜」时按剩菜熟食提交
    args.category = normalizeCategory(args.category || current.category, itemType)
    args.expiry_date = args.expiry_date || current.expiry_date || ''
  }
  if (req.name === 'clone_meal') {
    args.meal_type = args.meal_type || req.current?.meal_type || 'lunch'
  }
  if (req.name === 'save_meal_plan') {
    const draft = typeof args.draft === 'string' ? parseFoods(args.draft) : args.draft
    args.draft = draft && typeof draft === 'object' && !Array.isArray(draft) ? draft : clone(args)
  }
  if (req.name === 'apply_replace_plan_item') {
    const draft = typeof args.draft === 'string' ? parseFoods(args.draft) : args.draft
    args.draft = draft && typeof draft === 'object' && !Array.isArray(draft) ? draft : {}
    args.draft.ingredientsText = listText(args.draft.ingredients)
  }
  return args
}

const setPending = (data) => {
  pendingHitl.value = data
  hitlDrafts.value = (data?.action_requests || []).map(makeDraft)
}

const refreshSessions = async () => {
  sessions.value = await listAssistantSessions()
}

const restorePending = async (id) => {
  setPending(id ? await loadAssistantPending(id) : null)
  if (pendingHitl.value) scrollToEnd()
}

const openSession = async (id) => {
  historyOpen.value = false
  memoryOpen.value = false
  sessionId.value = id
  localStorage.setItem(sidKey(), id)
  const data = await loadAssistantHistory(id)
  messages.value = toUiMessages(data?.messages || [])
  await restorePending(id)
  scrollToEnd()
}

const startNew = async () => {
  const created = await createAssistantSession()
  if (!created?.session_id) return toast('没法新建会话')
  await refreshSessions()
  sessionId.value = created.session_id
  localStorage.setItem(sidKey(), created.session_id)
  messages.value = [WELCOME]
  setPending(null)
  historyOpen.value = false
  memoryOpen.value = false
}

const applyMemoryCenter = (data) => {
  memoryCenter.value = {
    safety: data?.safety || [],
    taste: data?.taste || [],
    candidates: data?.candidates || [],
    body: data?.body || {},
    candidate_count: data?.candidate_count || 0,
  }
}

const loadMemoryList = async () => {
  const res = await loadMemories()
  if (res?.code === 0 && res.data) applyMemoryCenter(res.data)
  else if (res && !res.offline && res.code !== 0) applyMemoryCenter({})
}

const resetMemoryForm = () => {
  editingId.value = null
  memContent.value = ''
  pendingMemoryConfirm.value = null
}

const formatMemoryTime = (value) => {
  if (!value) return ''
  return String(value).replace('T', ' ').slice(0, 16)
}

const toggleHistory = () => {
  historyOpen.value = !historyOpen.value
  if (historyOpen.value) memoryOpen.value = false
}

const toggleMemory = async () => {
  if (!store.token) {
    store.overlays.auth = true
    return toast('请先登录')
  }
  memoryOpen.value = !memoryOpen.value
  if (memoryOpen.value) {
    historyOpen.value = false
    await loadMemoryList()
  }
}

const closeDrawers = () => {
  historyOpen.value = false
  memoryOpen.value = false
}

const onSaveMemory = async (confirmed = false) => {
  const content = memContent.value.trim()
  if (!content) {
    toast('请填写要记住的内容')
    return
  }
  memSaving.value = true
  const res = editingId.value
    ? await updateMemory(editingId.value, { content })
    : await createMemory({ content, confirmed })
  memSaving.value = false
  if (res?.code === 0 && res.data?.needs_confirm) {
    pendingMemoryConfirm.value = res.data.pending
    return
  }
  if (res?.code === 0) {
    toast(editingId.value ? '已更新，当前对话下一轮生效' : '已记住，当前对话下一轮生效')
    if (res.data) applyMemoryCenter(res.data)
    else await loadMemoryList()
    resetMemoryForm()
  } else {
    toast(res?.message || '保存记忆失败')
  }
}

const confirmPendingMemory = async () => {
  if (!pendingMemoryConfirm.value) return
  memContent.value = pendingMemoryConfirm.value.content || memContent.value
  pendingMemoryConfirm.value = null
  await onSaveMemory(true)
}

const onEditMemory = (entry) => {
  if (entry.readonly || String(entry.id).startsWith('profile-')) {
    store.overlays.profileEdit = true
    return
  }
  editingId.value = entry.id
  memContent.value = entry.content || ''
}

const onDeleteMemory = async (entry) => {
  if (entry.readonly || String(entry.id).startsWith('profile-')) {
    store.overlays.profileEdit = true
    return
  }
  if (!window.confirm(`确定删除这条记忆吗？\n${entry.content}`)) return
  const res = await deleteMemory(entry.id)
  if (res?.code === 0) {
    toast('已删除，当前对话下一轮生效')
    if (res.data) applyMemoryCenter(res.data)
    else await loadMemoryList()
    if (editingId.value === entry.id) resetMemoryForm()
  } else {
    toast(res?.message || '删除记忆失败')
  }
}

const onAdoptCandidate = async (entry) => {
  const res = await adoptMemory(entry.id)
  if (res?.code === 0) {
    toast('已采用，今后推荐会参考这条')
    applyMemoryCenter(res.data)
  } else toast(res?.message || '采用失败')
}

const onObserveCandidate = async (entry) => {
  const res = await observeMemory(entry.id)
  if (res?.code === 0) toast('会继续观察，暂不当成事实')
  else toast(res?.message || '操作失败')
}

const onDiscardCandidate = async (entry) => {
  const res = await deleteMemory(entry.id)
  if (res?.code === 0) {
    toast('已放弃这条推断')
    applyMemoryCenter(res.data)
  } else toast(res?.message || '放弃失败')
}

const undoMemoryNotice = async (notice) => {
  if (!notice?.id) return
  const res = await deleteMemory(notice.id)
  if (res?.code === 0) {
    notice.undone = true
    toast('已撤销这条记忆')
  } else toast(res?.message || '撤销失败')
}

const editMemoryNotice = async (notice) => {
  memoryOpen.value = true
  await loadMemoryList()
  const entry = [...(memoryCenter.value.safety || []), ...(memoryCenter.value.taste || [])].find((item) => item.id === notice.id)
  if (entry) onEditMemory(entry)
  else store.overlays.profileEdit = true
}

const removeSession = async (id) => {
  if (!id) return
  const ok = await deleteAssistantSession(id)
  if (!ok) return toast('删除失败')
  await refreshSessions()
  if (sessionId.value === id) {
    const next = sessions.value[0]
    if (next) await openSession(next.session_id)
    else await startNew()
  }
}

const boot = async () => {
  await refreshSessions()
  const saved = localStorage.getItem(sidKey()) || ''
  const hit = sessions.value.find((s) => s.session_id === saved) || sessions.value[0]
  if (hit) await openSession(hit.session_id)
  else {
    sessionId.value = ''
    messages.value = [WELCOME]
    setPending(null)
  }
  if (store.token) {
    await loadMemoryList()
    if (memoryCenter.value.candidate_count) toast(`有 ${memoryCenter.value.candidate_count} 条待确认的模式，可在记忆中心处理`)
  }
}

watch(
  () => store.overlays.assistant,
  (open) => {
    if (!open) {
      closeDrawers()
      return
    }
    boot()
  }
)

const refreshAfterWrite = async () => {
  await Promise.all([loadProfile(), loadHome(), loadFridge(), loadLatestPlan()])
}

const applyStreamEvent = (pending, ev) => {
  if (ev.type === 'delta') {
    pending.loading = false
    pending.text += ev.text || ''
    scrollToEnd()
  } else if (ev.type === 'interrupt') {
    pending.loading = false
    pending.streaming = false
    setPending(ev.data || {})
    if (ev.data?.session_id) {
      sessionId.value = ev.data.session_id
      localStorage.setItem(sidKey(), ev.data.session_id)
    }
    pending.text = ''
    scrollToEnd()
  } else if (ev.type === 'result') {
    const data = ev.data || {}
    pending.text = data.answer || pending.text || '没得到有效回答'
    pending.sources = data.sources || []
    pending.intent = data.intent
    pending.memoryNotices = data.memory_notices || []
    if (!pending.recorded && pending.question && pending.text) {
      pending.recorded = true
      recordUsage('assistant', {
        title: pending.question.slice(0, 60),
        summary: String(pending.text).slice(0, 120),
        payload: {
          question: pending.question,
          answer: pending.text,
          sources: pending.sources,
          intent: pending.intent || '',
        },
      })
    }
    setPending(null)
    if (data.session_id) {
      sessionId.value = data.session_id
      localStorage.setItem(sidKey(), data.session_id)
    }
  } else if (ev.type === 'error') {
    pending.text = ev.message || '助手暂不可用'
  }
}

const ask = async (preset) => {
  if (waitingConfirm.value) return toast('请先确认或取消当前修改')
  const q = (preset ?? question.value).trim()
  if (q.length < 2) return toast('先输入一个问题')
  if (!store.token) {
    store.overlays.auth = true
    return toast('请先登录')
  }
  question.value = ''
  messages.value.push({ role: 'user', text: q })
  messages.value.push({ role: 'bot', text: '', loading: true, streaming: true })
  const pending = messages.value[messages.value.length - 1]
  pending.question = q
  loading.value = true
  scrollToEnd()
  const ok = await streamAssistant(q, sessionId.value || null, (ev) => applyStreamEvent(pending, ev))
  pending.loading = false
  pending.streaming = false
  if (!ok && !pending.text) pending.text = '助手暂不可用'
  else if (!pending.text && !waitingConfirm.value) pending.text = '没得到有效回答'
  else refreshSessions()
  loading.value = false
  scrollToEnd()
}

const packArgs = (name, draft, original = {}) => {
  if (name === 'add_fridge_item') {
    const itemType = draft.category === LEFTOVER_CATEGORY ? 'leftover' : 'ingredient'
    return {
      name: String(draft.name || '').trim(),
      quantity: String(qtyOf(draft.quantity)),
      location: draft.location || '冷藏',
      item_type: itemType,
      category: normalizeCategory(draft.category || DEFAULT_CATEGORY, itemType),
      expiry_date: draft.expiry_date || null,
    }
  }
  if (name === 'update_fridge_item') {
    const itemType = draft.category === LEFTOVER_CATEGORY ? 'leftover' : 'ingredient'
    return {
      item_id: Number(draft.item_id),
      name: String(draft.name || '').trim() || null,
      quantity: String(qtyOf(draft.quantity)),
      location: draft.location || null,
      item_type: itemType,
      category: normalizeCategory(draft.category || null, itemType) || null,
      expiry_date: draft.expiry_date || null,
    }
  }
  if (name === 'delete_fridge_item') return { item_id: Number(draft.item_id ?? original.item_id) }
  if (name === 'patch_profile') {
    const args = {}
    for (const field of PROFILE_FIELDS) {
      if (!(field.key in original) || original[field.key] == null) continue
      args[field.key] = field.type === 'number' ? Number(draft[field.key]) : draft[field.key]
    }
    for (const field of LIST_FIELDS) {
      if (!(field.key in original) || original[field.key] == null) continue
      args[field.key] = splitList(draft[`${field.key}Text`])
    }
    return args
  }
  if (name === 'log_meal') {
    return {
      foods: (draft.foods || []).map((f) => ({ name: String(f.name || '').trim(), weight_g: Number(f.weight_g) })),
      meal_type: draft.meal_type || 'lunch',
    }
  }
  if (name === 'clone_meal') return { meal_id: Number(draft.meal_id ?? original.meal_id), meal_type: draft.meal_type || null }
  if (name === 'delete_meal') return { meal_id: Number(draft.meal_id ?? original.meal_id) }
  if (name === 'save_meal_plan') return { draft: clone(draft.draft || {}) }
  if (name === 'apply_replace_plan_item') {
    const plan = clone(draft.draft || {})
    plan.ingredients = splitList(plan.ingredientsText ?? listText(plan.ingredients))
    delete plan.ingredientsText
    if (plan.calories !== undefined && plan.calories !== '') plan.calories = Number(plan.calories)
    return { item_id: Number(draft.item_id ?? original.item_id), draft: plan }
  }
  if (name === 'save_weekly_report') return {}
  return clone(original)
}

const changed = (a, b) => JSON.stringify(a) !== JSON.stringify(b)

const refreshMealPreview = async (index) => {
  const req = pendingHitl.value?.action_requests?.[index]
  const draft = hitlDrafts.value[index]
  if (!req || req.name !== 'log_meal' || !draft) return
  const foods = (draft.foods || []).filter((f) => f.name && Number(f.weight_g) > 0)
  if (!foods.length) {
    req.nutrition_preview = null
    return
  }
  try {
    const data = await analyzeManual(foods, draft.meal_type || 'lunch')
    req.nutrition_preview = {
      foods: (data.foods || []).map((f) => ({
        name: f.name,
        weight_g: f.weight_g,
        calories: f.nutrition?.calories || 0,
      })),
      calories: data.summary?.calories || 0,
      warnings: req.nutrition_preview?.warnings || [],
      unmatched: data.unmatched_names || [],
    }
  } catch {
    /* 预览失败时仍保留上次服务端热量 */
  }
}

const removeMealFood = (ri, fi) => {
  const draft = hitlDrafts.value[ri]
  if (!draft?.foods) return
  draft.foods.splice(fi, 1)
  refreshMealPreview(ri)
}

const decideHitl = async (type) => {
  if (!pendingHitl.value || !sessionId.value) return
  if (type === 'approve' && pendingBlocked.value) return toast('当前确认信息不完整，请先取消')
  const requests = pendingHitl.value.action_requests || []
  let decisions
  if (type === 'reject') {
    decisions = (requests.length ? requests : [{}]).map(() => ({ type: 'reject' }))
  } else {
    decisions = requests.map((req, i) => {
      const original = req.args || {}
      const baseline = packArgs(req.name, makeDraft(req), original)
      const args = packArgs(req.name, hitlDrafts.value[i] || makeDraft(req), original)
      if (!changed(args, baseline)) return { type: 'approve' }
      return { type: 'edit', edited_action: { name: req.name, args } }
    })
    if (!decisions.length) decisions = [{ type: 'approve' }]
  }
  messages.value.push({ role: 'bot', text: '', loading: true, streaming: true })
  const pending = messages.value[messages.value.length - 1]
  pending.question = type === 'approve' ? '确认执行助手建议的修改' : '取消助手建议的修改'
  loading.value = true
  setPending(null)
  scrollToEnd()
  const ok = await resumeAssistant(sessionId.value, decisions, (ev) => applyStreamEvent(pending, ev))
  pending.loading = false
  pending.streaming = false
  if (!ok && !pending.text) pending.text = '助手暂不可用'
  else if (!pending.text && !waitingConfirm.value) pending.text = type === 'approve' ? '已按确认结果继续。' : '已取消这项修改。'
  if (type === 'approve' && !waitingConfirm.value) await refreshAfterWrite()
  loading.value = false
  refreshSessions()
  scrollToEnd()
}

const mealTitle = (meal) => {
  if (!meal) return ''
  const names = (meal.items || []).map((it) => it.name).join('、')
  return `${MEAL_LABEL[meal.meal_type] || meal.meal_type} · ${names || '未命名'}`
}
</script>

<template>
  <div class="overlay feature asst-overlay" :class="{ open: store.overlays.assistant }">
    <div class="feature-panel asst-panel">
      <div class="asst-top">
        <button type="button" class="asst-history-btn" title="对话历史" aria-label="对话历史" @click="toggleHistory">
          <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
            <path fill="currentColor" d="M5 4h11a3 3 0 0 1 3 3v6a3 3 0 0 1-3 3H10l-4.2 3.2A1 1 0 0 1 4 18.4V7a3 3 0 0 1 1-2.24V4zm2 4v2h8V8H7zm0 4v2h5v-2H7z"/>
          </svg>
        </button>
        <button type="button" class="asst-new-btn" title="新建会话" aria-label="新建会话" :disabled="loading" @click="startNew">＋</button>
        <div class="f-title">健康 AI 助手</div>
        <button type="button" class="asst-mem-btn" title="记忆中心" aria-label="记忆中心" @click="toggleMemory">
          <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
            <path fill="currentColor" d="M12 3a7 7 0 0 0-7 7c0 2.4 1.2 4.2 2.4 5.6.5.6.8 1.3.8 2.1V19a1 1 0 0 0 1 1h5.6a1 1 0 0 0 1-1v-1.3c0-.8.3-1.5.8-2.1C17.8 14.2 19 12.4 19 10a7 7 0 0 0-7-7zm-2.2 16h4.4v.6H9.8V19z"/>
          </svg>
        </button>
        <button type="button" class="asst-close" title="关闭" @click="closeOverlay('assistant')">×</button>
      </div>

      <div class="asst-history-mask" :class="{ open: historyOpen || memoryOpen }" @click="closeDrawers"></div>
      <aside class="asst-history" :class="{ open: historyOpen }" :aria-hidden="!historyOpen" :inert="!historyOpen">
        <div class="asst-history-title">对话历史</div>
        <button
          v-for="s in sessions"
          :key="s.session_id"
          type="button"
          class="asst-session"
          :class="{ on: s.session_id === sessionId }"
          :disabled="loading"
          @click="openSession(s.session_id)"
        >
          <span class="asst-session-title">{{ s.title || '新对话' }}</span>
          <span class="asst-session-del" @click.stop="removeSession(s.session_id)">×</span>
        </button>
      </aside>

      <aside class="asst-memory" :class="{ open: memoryOpen }" :aria-hidden="!memoryOpen" :inert="!memoryOpen">
        <div class="asst-history-title">记忆中心</div>
        <p class="asst-mem-note">系统记住的内容都在这里。你可以随时修改或删除，修改会在当前对话下一轮生效。</p>

        <section class="mc-section">
          <div class="mc-sec-head"><span class="mc-dot safety"></span><b>安全与禁忌</b><small>推荐前优先过滤</small></div>
          <p class="pf-empty" v-if="!memoryCenter.safety?.length">暂无安全与禁忌。</p>
          <article v-for="m in memoryCenter.safety" :key="m.id" class="mc-card safety">
            <div class="mc-name">{{ m.content }} <span class="mc-badge">{{ m.status_label || '已确认' }}</span></div>
            <div class="mc-meta">{{ m.tone === 'taste_avoid' ? '口味忌口' : '安全硬约束' }} · {{ m.source_label || '你明确告诉我的' }}<span v-if="m.updated_at"> · {{ formatMemoryTime(m.updated_at) }}</span></div>
            <div class="pf-mem-ops">
              <button class="pf-mini-btn" @click="onEditMemory(m)">编辑</button>
              <button class="pf-mini-btn danger" @click="onDeleteMemory(m)">删除</button>
            </div>
          </article>
        </section>

        <section class="mc-section">
          <div class="mc-sec-head"><span class="mc-dot body"></span><b>身体与目标</b><small>来自健康档案</small></div>
          <div class="mc-grid">
            <button type="button" class="mc-metric" @click="store.overlays.profileEdit = true"><span>身高</span><b>{{ memoryCenter.body?.height_cm || '—' }} cm</b><small>你填写的</small></button>
            <button type="button" class="mc-metric" @click="store.overlays.profileEdit = true"><span>体重</span><b>{{ memoryCenter.body?.weight_kg || '—' }} kg</b><small>{{ formatMemoryTime(memoryCenter.body?.updated_at) || '当前档案' }}</small></button>
            <button type="button" class="mc-metric" @click="store.overlays.profileEdit = true"><span>活动量</span><b>{{ ACTIVITY_LABEL[memoryCenter.body?.activity_level] || memoryCenter.body?.activity_level || '—' }}</b><small>用于估算能量需求</small></button>
            <button type="button" class="mc-metric" @click="store.overlays.profileEdit = true"><span>饮食目标</span><b>{{ GOAL_LABEL[memoryCenter.body?.goal] || memoryCenter.body?.goal || '—' }}</b><small>当前目标</small></button>
          </div>
        </section>

        <section class="mc-section">
          <div class="mc-sec-head"><span class="mc-dot taste"></span><b>口味与习惯</b><small>让推荐更合口味</small></div>
          <p class="pf-empty" v-if="!memoryCenter.taste?.length">还没有口味与习惯。可以直接在下方添加。</p>
          <article v-for="m in memoryCenter.taste" :key="m.id" class="mc-card">
            <div class="mc-name">{{ m.content }} <span class="mc-badge">{{ m.status_label || '已确认' }}</span></div>
            <div class="mc-meta">{{ m.source_label || '你明确告诉我的' }}<span v-if="m.updated_at"> · {{ formatMemoryTime(m.updated_at) }}</span></div>
            <div class="pf-mem-ops">
              <button class="pf-mini-btn" @click="onEditMemory(m)">编辑</button>
              <button class="pf-mini-btn danger" @click="onDeleteMemory(m)">删除</button>
            </div>
          </article>
        </section>

        <section class="mc-section">
          <div class="mc-sec-head"><span class="mc-dot ai"></span><b>AI 发现的模式</b><small>确认后才会长期记住</small></div>
          <p class="pf-empty" v-if="!memoryCenter.candidates?.length">暂无待确认的模式。</p>
          <article v-for="m in memoryCenter.candidates" :key="m.id" class="mc-card candidate">
            <div class="mc-name">{{ m.content }} <span class="mc-badge pending">待确认</span></div>
            <div class="mc-meta">{{ m.source_label || '根据记录推断' }} · 这不是健康诊断</div>
            <div class="mc-decisions">
              <button type="button" class="adopt" @click="onAdoptCandidate(m)">采用</button>
              <button type="button" @click="onObserveCandidate(m)">继续观察</button>
              <button type="button" @click="onDiscardCandidate(m)">放弃</button>
            </div>
          </article>
        </section>

        <div class="pf-mem-form">
          <label class="pf-field">
            <span>{{ editingId ? '编辑这条记忆' : '添加一条记忆' }}</span>
            <input class="pf-input" v-model="memContent" maxlength="80" placeholder="例如：我喜欢清淡，不吃香菜">
          </label>
          <p class="asst-mem-note">直接用一句话告诉我即可，系统会自动分类。涉及过敏或健康限制时，我会再向你确认。</p>
          <div v-if="pendingMemoryConfirm" class="mc-card candidate">
            <div class="mc-name">{{ pendingMemoryConfirm.content }}</div>
            <div class="mc-meta">{{ pendingMemoryConfirm.message }}</div>
            <div class="mc-decisions">
              <button type="button" class="adopt" @click="confirmPendingMemory">确认记住</button>
              <button type="button" @click="pendingMemoryConfirm = null">取消</button>
            </div>
          </div>
          <div class="pf-mem-actions">
            <button class="btn btn-primary half pf-mem-save" :disabled="memSaving" @click="onSaveMemory()">
              {{ memSaving ? '保存中...' : editingId ? '更新' : '添加' }}
            </button>
            <button v-if="editingId" class="btn btn-dark half pf-mem-save" @click="resetMemoryForm">取消编辑</button>
          </div>
        </div>
      </aside>

      <div class="f-body asst-body">
        <div class="asst-list" ref="scroller">
          <div class="asst-msg" :class="m.role" v-for="(m, i) in messages" :key="i" v-show="m.role === 'user' || m.loading || m.text || m.sources?.length">
            <div class="asst-avatar">{{ m.role === 'bot' ? '🥝' : '我' }}</div>
            <div class="asst-bubble">
              <div v-if="m.loading && !m.text" class="asst-typing">正在想…</div>
              <template v-else>
                <div v-if="m.role === 'user'" class="asst-text">{{ m.text }}</div>
                <AssistantMarkdown v-else :text="m.text" :live="!!m.streaming" />
                <div v-if="m.sources?.length" class="asst-sources">
                  <div v-for="(s, si) in m.sources" :key="si" class="asst-source">
                    [{{ s.ref || si + 1 }}] {{ s.source }} · {{ s.section }}
                  </div>
                </div>
                <div v-for="(notice, ni) in m.memoryNotices || []" :key="ni" class="asst-mem-notice" v-show="!notice.undone">
                  <span>{{ notice.text }}</span>
                  <button v-if="notice.undo" type="button" @click="undoMemoryNotice(notice)">撤销</button>
                  <button type="button" @click="editMemoryNotice(notice)">编辑</button>
                </div>
              </template>
            </div>
          </div>

          <div v-if="pendingHitl" class="asst-hitl">
            <div class="asst-hitl-title">请确认这项修改</div>
            <p class="muted">确认前不会写入。可以直接改下面的内容再确认。</p>
            <div v-for="(req, ri) in pendingHitl.action_requests || []" :key="ri" class="asst-hitl-item">
              <div class="asst-hitl-name">{{ ACTION_LABEL[req.name] || req.description || '待确认修改' }}</div>
              <p v-if="req.missing_target" class="muted">{{ missingHint(req) }}</p>

              <template v-else-if="hitlDrafts[ri] && (req.name === 'add_fridge_item' || req.name === 'update_fridge_item')">
                <label class="asst-hitl-field">名称<input v-model="hitlDrafts[ri].name"></label>
                <label class="asst-hitl-field">数量
                  <div class="asst-hitl-stepper">
                    <button type="button" aria-label="减少数量" :disabled="qtyOf(hitlDrafts[ri].quantity) <= 1" @click="bumpQty(ri, -1)">−</button>
                    <input
                      inputmode="numeric"
                      pattern="[0-9]*"
                      :value="hitlDrafts[ri].quantity"
                      @input="hitlDrafts[ri].quantity = String($event.target.value || '').replace(/[^\d]/g, '')"
                      @blur="hitlDrafts[ri].quantity = qtyOf(hitlDrafts[ri].quantity)"
                    >
                    <button type="button" aria-label="增加数量" @click="bumpQty(ri, 1)">+</button>
                  </div>
                </label>
                <label class="asst-hitl-field">位置
                  <select v-model="hitlDrafts[ri].location">
                    <option>冷藏</option><option>冷冻</option><option>常温</option>
                  </select>
                </label>
                <label class="asst-hitl-field">分类
                  <select v-model="hitlDrafts[ri].category">
                    <option v-for="c in FRIDGE_CATEGORIES" :key="c">{{ c }}</option>
                  </select>
                </label>
                <p v-if="hitlDrafts[ri].category === LEFTOVER_CATEGORY" class="muted">将按「剩菜熟食」保存</p>
                <label class="asst-hitl-field">到期日<input type="date" v-model="hitlDrafts[ri].expiry_date"></label>
              </template>

              <template v-else-if="req.name === 'delete_fridge_item'">
                <p>将删除：{{ req.current?.name }} {{ req.current?.quantity || '' }}</p>
              </template>

              <template v-else-if="req.name === 'patch_profile'">
                <label v-for="field in PROFILE_FIELDS" v-show="field.key in (req.args || {}) && req.args[field.key] != null" :key="field.key" class="asst-hitl-field">
                  {{ field.label }}
                  <select v-if="field.type === 'select'" v-model="hitlDrafts[ri][field.key]">
                    <option v-for="opt in field.options" :key="opt.v" :value="opt.v">{{ opt.t }}</option>
                  </select>
                  <input v-else :type="field.type || 'text'" v-model="hitlDrafts[ri][field.key]">
                </label>
                <label v-for="field in LIST_FIELDS" v-show="field.key in (req.args || {}) && req.args[field.key] != null" :key="field.key" class="asst-hitl-field">
                  {{ field.label }}<input v-model="hitlDrafts[ri][field.key + 'Text']" placeholder="多项用顿号分隔">
                </label>
              </template>

              <template v-else-if="req.name === 'log_meal'">
                <label class="asst-hitl-field">餐次
                  <select v-model="hitlDrafts[ri].meal_type" @change="refreshMealPreview(ri)">
                    <option value="breakfast">早餐</option>
                    <option value="lunch">午餐</option>
                    <option value="dinner">晚餐</option>
                    <option value="snack">加餐</option>
                  </select>
                </label>
                <div v-for="(food, fi) in hitlDrafts[ri].foods" :key="fi" class="asst-hitl-food">
                  <input v-model="food.name" placeholder="菜名" @blur="refreshMealPreview(ri)">
                  <input type="number" v-model="food.weight_g" placeholder="克重" @blur="refreshMealPreview(ri)">
                  <span>g</span>
                  <button
                    type="button"
                    class="asst-hitl-food-del"
                    title="删除这个食材"
                    aria-label="删除这个食材"
                    @click="removeMealFood(ri, fi)"
                  >×</button>
                </div>
                <p v-if="!hitlDrafts[ri].foods?.length" class="muted">已删除全部食物，请点击「取消」后重新说明这餐。</p>
                <p v-if="req.nutrition_preview" class="muted">
                  服务端换算约 {{ Math.round(req.nutrition_preview.calories || 0) }} kcal
                  <span v-if="req.nutrition_preview.warnings?.length"> · 注意可能含 {{ req.nutrition_preview.warnings.join('、') }}</span>
                  <span v-if="req.nutrition_preview.unmatched?.length"> · {{ req.nutrition_preview.unmatched.join('、') }} 暂无营养数据，未计入热量</span>
                </p>
              </template>

              <template v-else-if="req.name === 'clone_meal' || req.name === 'delete_meal'">
                <p>{{ req.name === 'clone_meal' ? '将复刻' : '将删除' }}：{{ mealTitle(req.current) }}</p>
                <label v-if="req.name === 'clone_meal'" class="asst-hitl-field">记到
                  <select v-model="hitlDrafts[ri].meal_type">
                    <option value="breakfast">早餐</option>
                    <option value="lunch">午餐</option>
                    <option value="dinner">晚餐</option>
                    <option value="snack">加餐</option>
                  </select>
                </label>
              </template>

              <template v-else-if="hitlDrafts[ri] && req.name === 'save_meal_plan'">
                <p class="muted">{{ hitlDrafts[ri].draft?.summary_text || '将保存当前预览方案' }}</p>
                <div v-for="day in hitlDrafts[ri].draft?.days || []" :key="day.day_index" class="asst-hitl-plan">
                  <b>第 {{ day.day_index }} 天</b>
                  <label v-for="(meal, mi) in day.meals || []" :key="mi" class="asst-hitl-field">
                    {{ MEAL_LABEL[meal.meal_type] || meal.meal_type }}
                    <input v-model="meal.dish_name">
                  </label>
                </div>
              </template>

              <template v-else-if="hitlDrafts[ri] && req.name === 'apply_replace_plan_item'">
                <p class="muted">将替换：第 {{ req.current?.day_index }} 天 {{ MEAL_LABEL[req.current?.meal_type] || req.current?.meal_type }} · {{ req.current?.dish_name }}</p>
                <label class="asst-hitl-field">新菜名<input v-model="hitlDrafts[ri].draft.dish_name"></label>
                <label class="asst-hitl-field">食材<input v-model="hitlDrafts[ri].draft.ingredientsText" placeholder="多项用顿号分隔"></label>
                <label class="asst-hitl-field">热量<input type="number" v-model="hitlDrafts[ri].draft.calories"></label>
              </template>

              <template v-else-if="req.name === 'save_weekly_report'">
                <p>将生成并保存近 7 天营养周报。</p>
              </template>

              <template v-else-if="req.name === 'manage_memory'">
                <p>将记住：{{ req.args?.content || '这条信息' }}</p>
              </template>
            </div>
            <div class="asst-hitl-actions">
              <button class="btn btn-primary" :disabled="confirmDisabled" @click="decideHitl('approve')">确认</button>
              <button class="btn btn-dark" :disabled="loading" @click="decideHitl('reject')">取消</button>
            </div>
          </div>
        </div>

        <div class="asst-presets">
          <button v-for="p in PRESETS" :key="p" type="button" class="asst-preset" :disabled="sendLocked" @click="ask(p)">{{ p }}</button>
        </div>
        <div class="asst-input">
          <input v-model="question" :placeholder="waitingConfirm ? '请先确认或取消当前修改' : PLACEHOLDER" :disabled="sendLocked" @keyup.enter="ask()">
          <button type="button" class="asst-send" title="发送" aria-label="发送" :disabled="sendLocked" @click="ask()">
            <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
              <path fill="currentColor" d="M12 4.5 5.8 10.7l1.4 1.4L11 8.3V19h2V8.3l3.8 3.8 1.4-1.4z"/>
            </svg>
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
