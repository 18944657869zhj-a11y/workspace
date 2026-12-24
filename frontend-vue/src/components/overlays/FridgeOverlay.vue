<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { closeOverlay, openOverlay, setStep, store } from '../../store'
import { API_BASE, compressImage, loadFridge, localDate, post, put, safeJson } from '../../api'
import { toast } from '../../ui'
import { recordUsage } from '../../usage'
import FridgeItemForm from '../FridgeItemForm.vue'
import {
  FRIDGE_CATEGORIES,
  INGREDIENT_LOCATIONS,
  LEFTOVER_CATEGORY,
  STATE_LABEL,
  expiryText,
  filterFridgeItems,
  findDuplicateItem,
  mergeQuantityText,
  partitionPrepItems,
  toDraftItem,
  toFridgePayload,
  toggleAllFridgeItems,
  validateShelfLifeDays,
} from '../../fridge-utils'

const CATEGORIES = FRIDGE_CATEGORIES
const fridge = ref({ items: [], counts: {} })
const searchKw = ref('')
const filters = reactive({ category: '', location: '', expiry: '' })
const checked = ref([])
const drafts = ref([])
const editorMode = ref('manual')
const editingId = ref(null)
const dirty = ref(false)
const saving = ref(false)
const recognizing = ref(false)
const photoPreview = ref('')
const deleteVisible = ref(false)
const deleteCandidates = ref([])
const deleting = ref(false)
const prepVisible = ref(false)

const blankItem = () => toDraftItem({}, { defaultProductionDate: localDate() })
const loadData = async () => {
  fridge.value = await loadFridge()
  const ids = fridge.value.items.map((item) => item.id)
  checked.value = checked.value.filter((id) => ids.includes(id))
}

watch(() => store.overlays.fridge, (open) => {
  if (open) {
    setStep('fridge', 'main')
    loadData()
  } else {
    checked.value = []
    prepVisible.value = false
    deleteVisible.value = false
    dirty.value = false
  }
})
watch(drafts, () => { dirty.value = true }, { deep: true })

const filteredItems = computed(() => filterFridgeItems(fridge.value.items || [], {
  search: searchKw.value, category: filters.category, location: filters.location, expiry: filters.expiry,
}))
const countChips = computed(() => ['expired', 'expiring', 'soon', 'fresh', 'unknown']
  .filter((state) => fridge.value.counts?.[state])
  .map((state) => ({ state, label: STATE_LABEL[state], count: fridge.value.counts[state] })))
const hasItems = computed(() => (fridge.value.items || []).length > 0)
const hasFilters = computed(() => searchKw.value || filters.category || filters.location || filters.expiry)
const selectedItems = computed(() => fridge.value.items.filter((item) => checked.value.includes(item.id)))
const allChecked = computed(() => filteredItems.value.length > 0
  && filteredItems.value.every((item) => checked.value.includes(item.id)))
const prepGroups = computed(() => partitionPrepItems(selectedItems.value))
const editorTitle = computed(() => ({ manual: '手动录入物品', recognize: '确认识别结果', edit: '查看 / 编辑物品' }[editorMode.value]))

const resetFilters = () => {
  searchKw.value = ''
  filters.category = filters.location = filters.expiry = ''
}
const selectExpiry = (state) => { filters.expiry = filters.expiry === state ? '' : state }
const toggleOne = (id) => {
  checked.value = checked.value.includes(id) ? checked.value.filter((x) => x !== id) : [...checked.value, id]
}
const toggleAll = () => { checked.value = toggleAllFridgeItems(checked.value, filteredItems.value) }

const openEditor = (items, mode, id = null) => {
  drafts.value = items.map((item) => toDraftItem(item, {
    defaultProductionDate: mode === 'manual' ? localDate() : '',
  }))
  editorMode.value = mode
  editingId.value = id
  dirty.value = false
  setStep('fridge', 'editor')
  nextTick(() => { dirty.value = false })
}
const goManual = () => openEditor([blankItem()], 'manual')
const openDetail = (item) => {
  if (!item?.id) return toast('物品数据异常，请刷新后再试')
  openEditor([item], 'edit', item.id)
}
const leaveEditor = () => {
  if (dirty.value && !window.confirm('当前内容尚未保存，确定离开吗？')) return
  dirty.value = false
  setStep('fridge', editorMode.value === 'edit' ? 'main' : 'photo')
}
const addDraft = () => { drafts.value.push(blankItem()) }
const removeDraft = (index) => { drafts.value.splice(index, 1) }

const onPhoto = async (event) => {
  const file = event.target.files[0]
  if (!file || recognizing.value) return
  if (photoPreview.value) URL.revokeObjectURL(photoPreview.value)
  photoPreview.value = URL.createObjectURL(file)
  recognizing.value = true
  try {
    const body = new FormData()
    body.append('image', await compressImage(file))
    const d = await safeJson(`${API_BASE}/fridge/recognize`, { method: 'POST', body })
    if (d?.code !== 0) return toast(d?.message || '识别失败，可改用手动录入')
    if (!d.data?.items?.length) return toast('没有识别到物品，请换张照片或手动录入')
    recordUsage('fridge', {
      title: '拍照识别冰箱物品',
      summary: `识别到 ${d.data.items.length} 件：${d.data.items.slice(0, 4).map((it) => it.name).join('、')}`,
      payload: { action: 'recognize', items: d.data.items },
    })
    openEditor(d.data.items, 'recognize')
  } finally {
    recognizing.value = false
    event.target.value = ''
  }
}

const stripMergeMeta = ({ mergeId, ...payload }) => payload

const resolveDuplicates = (payloads) => {
  const existing = fridge.value.items || []
  const excludeId = editorMode.value === 'edit' ? editingId.value : null
  const resolved = []
  for (const payload of payloads) {
    const dup = findDuplicateItem(payload, existing, excludeId)
    if (!dup) {
      resolved.push(payload)
      continue
    }
    const choice = window.confirm(
      `已有「${dup.name}」（${dup.quantity}，${dup.location}）。\n确定：合并数量\n取消：仍然新增`,
    )
    if (choice) {
      resolved.push({
        ...payload,
        mergeId: dup.id,
        quantity: mergeQuantityText(dup.quantity, payload.quantity),
      })
    } else {
      resolved.push(payload)
    }
  }
  return resolved
}

const saveDrafts = async () => {
  if (saving.value || !drafts.value.length) return
  if (drafts.value.some((item) => !validateShelfLifeDays(item.shelf_life_days))) {
    return toast('保质期天数需为 1-3650 的整数，未知可留空')
  }
  const payloads = drafts.value.map(toFridgePayload)
  if (payloads.some((item) => !item.name)) return toast('请填写每一件物品的名称')

  const resolved = resolveDuplicates(payloads)
  saving.value = true
  try {
    let d = { code: 0, data: { success: true } }
    if (editorMode.value === 'edit') {
      const target = resolved[0]
      const body = stripMergeMeta(target)
      if (target.mergeId) {
        d = await put(`/fridge/ingredients/${target.mergeId}`, body)
        if (d?.code === 0 && editingId.value !== target.mergeId) {
          const removed = await post('/fridge/ingredients/batch-delete', { ids: [editingId.value] })
          if (removed?.code !== 0) return toast(removed?.message || '合并后清理失败，请重试')
        }
      } else {
        d = await put(`/fridge/ingredients/${editingId.value}`, body)
      }
    } else {
      const merges = resolved.filter((item) => item.mergeId)
      const creates = resolved.filter((item) => !item.mergeId).map(stripMergeMeta)
      for (const item of merges) {
        d = await put(`/fridge/ingredients/${item.mergeId}`, stripMergeMeta(item))
        if (d?.code !== 0 || d.data?.success === false) return toast(d?.message || '合并失败，请重试')
      }
      if (creates.length === 1 && editorMode.value === 'manual') {
        d = await post('/fridge/ingredients', creates[0])
      } else if (creates.length) {
        d = await post('/fridge/ingredients/batch', { items: creates })
      }
    }
    if (d?.code !== 0 || d.data?.success === false) return toast(d?.message || '保存失败，请重试')
    dirty.value = false
    await loadData()
    setStep('fridge', 'main')
    toast(editorMode.value === 'edit' ? '修改已保存' : `已入库 ${resolved.length} 件物品`)
  } finally {
    saving.value = false
  }
}

const requestDelete = (items) => {
  if (!items.length) return
  deleteCandidates.value = items
  deleteVisible.value = true
}
const confirmDelete = async () => {
  if (deleting.value) return
  deleting.value = true
  try {
    const ids = deleteCandidates.value.map((item) => item.id).filter(Boolean)
    if (!ids.length) return toast('没有可删除的物品')
    const d = await post('/fridge/ingredients/batch-delete', { ids })
    if (d?.code !== 0) return toast(d?.message || '删除失败，请重试')
    checked.value = checked.value.filter((id) => !ids.includes(id))
    deleteVisible.value = false
    if (store.steps.fridge === 'editor') {
      dirty.value = false
      setStep('fridge', 'main')
    }
    await loadData()
    toast(`已删除 ${d.data.deleted} 件物品`)
  } finally {
    deleting.value = false
  }
}

const goCook = () => {
  const names = [...new Set(prepGroups.value.eligible.map((item) => item.name))]
  if (!names.length) return
  recordUsage('fridge', {
    title: '备菜单 · 带入烹饪助手',
    summary: `${names.length} 种食材：${names.slice(0, 5).join('、')}`,
    payload: {
      action: 'prep',
      items: prepGroups.value.eligible.map((item) => ({
        name: item.name,
        quantity: item.quantity,
        location: item.location,
        category: item.category,
        expiry_date: item.expiry_date,
      })),
    },
  })
  store.cookPrefill = names
  prepVisible.value = false
  checked.value = []
  closeOverlay('fridge')
  openOverlay('cook', 'main')
}
</script>

<template>
  <div class="overlay feature" :class="{ open: store.overlays.fridge }">
    <div class="feature-panel">
      <div class="fstep" v-show="store.steps.fridge === 'main'">
        <div class="f-hero">
          <div class="f-back" @click="closeOverlay('fridge')">←</div>
          <div class="f-title">冰箱管家</div>
          <div class="hero-row">
            <div class="f-desc big">食材和剩菜都能归置。点击物品可查看编辑，勾选后可批量删除或带去烹饪。</div>
            <div class="hero-art">🥝🧊</div>
          </div>
        </div>
        <div class="f-body">
          <div class="f-search"><input v-model="searchKw" placeholder="搜索名称、别名或备注"><span>🔍</span></div>
          <div class="f-filters">
            <select v-model="filters.category" aria-label="按类型筛选"><option value="">全部类型</option><option v-for="c in CATEGORIES" :key="c" :value="c">{{ c }}</option></select>
            <select v-model="filters.location" aria-label="按位置筛选"><option value="">全部位置</option><option v-for="loc in INGREDIENT_LOCATIONS" :key="loc" :value="loc">{{ loc }}</option></select>
            <select v-model="filters.expiry" aria-label="按保质期筛选"><option value="">全部保质期</option><option v-for="(label, state) in STATE_LABEL" :key="state" :value="state">{{ label }}</option></select>
          </div>
          <div class="f-toolbar">
            <label class="f-check"><input type="checkbox" :checked="allChecked" :disabled="!filteredItems.length" @change="toggleAll"> 全选当前结果</label>
            <span class="f-result-count">{{ filteredItems.length }} 件</span>
            <button v-if="hasFilters" class="f-text-btn" @click="resetFilters">清除筛选</button>
          </div>
          <div class="f-counts">
            <span v-for="c in countChips" :key="c.state" class="status-badge" :class="[c.state, { active: filters.expiry === c.state }]" @click="selectExpiry(c.state)">{{ c.label }} {{ c.count }}</span>
          </div>
          <div class="f-list">
            <div class="f-item" v-for="it in filteredItems" :key="it.id" @click="openDetail(it)">
              <input class="fi-check" type="checkbox" :checked="checked.includes(it.id)" @click.stop @change="toggleOne(it.id)">
              <div class="fi-main">
                <div class="fi-head"><b>{{ it.name }}</b><span class="fi-kind">{{ it.item_type === 'leftover' ? LEFTOVER_CATEGORY : it.category }}</span></div>
                <div class="fi-meta">{{ it.quantity }} · {{ it.location }}<span v-if="it.note"> · {{ it.note }}</span></div>
              </div>
              <span class="status-badge" :class="it.state">{{ expiryText(it) }}</span>
              <span class="fi-chevron">›</span>
            </div>
          </div>
          <div v-if="!hasItems" class="f-empty">🧊 冰箱空空如也，快去添加点物品吧！</div>
          <div v-else-if="!filteredItems.length" class="f-empty">没有符合条件的物品，试试清除筛选。</div>
          <div class="f-action-dock">
            <div v-if="checked.length" class="f-selection">已选 {{ checked.length }} 项 <button class="f-text-btn" @click="checked = []">取消选择</button></div>
            <div class="f-footbtns">
              <button v-if="!checked.length" class="btn btn-dark half" @click="setStep('fridge', 'photo')">+ 新增物品</button>
              <button v-else class="btn btn-dark half" @click="requestDelete(selectedItems)">批量删除（{{ checked.length }}）</button>
              <button class="btn btn-primary half" :disabled="!checked.length" @click="prepVisible = true">备菜单（{{ checked.length }}）</button>
            </div>
          </div>
        </div>
      </div>

      <div class="fstep" v-show="store.steps.fridge === 'photo'">
        <div class="f-hero">
          <div class="f-back" @click="setStep('fridge', 'main')">←</div>
          <div class="f-title">新增冰箱物品</div>
          <div class="hero-row"><div class="f-desc big">可拍摄食材或剩菜。识别后先核对再入库，名称、数量和日期都可以修改。</div><div class="hero-art">🥝</div></div>
        </div>
        <div class="f-body">
          <label class="camera-btn" :class="{ disabled: recognizing }"><input type="file" accept="image/*" hidden :disabled="recognizing" @change="onPhoto">{{ recognizing ? '正在识别，请稍候…' : '📷 拍照/上传' }}</label>
          <div class="sample-row">
            <div class="sample"><div class="sample-img">🥚</div><div class="sample-label">尽量拍到物品正面整体</div></div>
            <div class="sample"><div class="sample-img">📅</div><div class="sample-label">生产日期和保质期清晰可见</div></div>
          </div>
          <button class="btn btn-primary" style="margin-top:20px" @click="goManual">手动录入</button>
        </div>
      </div>

      <div class="fstep" v-show="store.steps.fridge === 'editor'">
        <div class="f-hero"><div class="f-back" @click="leaveEditor">←</div><div class="f-title">{{ editorTitle }}</div></div>
        <div class="f-body">
          <img v-if="editorMode === 'recognize' && photoPreview" class="f-photo-preview" :src="photoPreview" alt="待识别照片">
          <div v-if="editorMode === 'recognize'" class="f-ai-note">请重点核对数量、存放位置和日期。AI 无法确定的日期可留空，确认后才会入库。</div>
          <div v-if="editorMode === 'edit'" class="f-added-at">入库时间：{{ drafts[0]?.added_at || '—' }}</div>
          <FridgeItemForm
            v-for="(item, index) in drafts"
            :key="`${editorMode}-${editingId || 'new'}-${index}`"
            v-model="drafts[index]"
            :index="index"
            :show-head="editorMode !== 'edit'"
            :removable="editorMode !== 'edit' && drafts.length > 1"
            :show-ai="editorMode === 'recognize'"
            @remove="removeDraft(index)"
          />
          <div v-if="!drafts.length" class="f-empty">已移除全部草稿，可重新添加。</div>
          <button v-if="editorMode !== 'edit'" class="btn btn-dark" style="margin-top:12px" @click="addDraft">+ 补充一件物品</button>
          <button class="btn btn-primary" style="margin-top:16px" :disabled="saving || !drafts.length" @click="saveDrafts">{{ saving ? '正在保存…' : editorMode === 'edit' ? '保存修改' : `确认入库（${drafts.length}）` }}</button>
          <button v-if="editorMode === 'edit'" class="f-delete-single" @click="requestDelete([drafts[0]])">删除此物品</button>
          <div class="disclaimer">{{ editorMode === 'recognize' ? 'AI 识别信息仅供核对，确认后以你修改的内容为准。' : '保质期未知时可留空，该物品不会参与临期提醒。' }}</div>
        </div>
      </div>

      <div class="modal" v-show="deleteVisible">
        <div class="modal-card">
          <div class="modal-title">确认删除 {{ deleteCandidates.length }} 件物品？</div>
          <div class="modal-list"><div v-for="item in deleteCandidates.slice(0, 6)" :key="item.id">· {{ item.name }}（{{ item.quantity }}）</div><div v-if="deleteCandidates.length > 6">等 {{ deleteCandidates.length }} 件物品</div></div>
          <div class="modal-actions"><button class="btn btn-dark half" @click="deleteVisible = false">取消</button><button class="btn btn-primary half" :disabled="deleting" @click="confirmDelete">{{ deleting ? '删除中…' : '确认删除' }}</button></div>
        </div>
      </div>

      <div class="modal" v-show="prepVisible">
        <div class="modal-card">
          <div class="modal-title">确认备菜单</div>
          <div class="prep-section"><b>带入烹饪助手（{{ prepGroups.eligible.length }}）</b><div class="prep-chips"><span v-for="item in prepGroups.eligible" :key="item.id">{{ item.name }}<i @click="toggleOne(item.id)">×</i></span></div></div>
          <div v-if="prepGroups.excluded.length" class="prep-section excluded"><b>不会带入（{{ prepGroups.excluded.length }}）</b><div v-for="item in prepGroups.excluded" :key="item.id">{{ item.name }}：{{ item.reason }}</div></div>
          <p class="prep-note">跳转后仍可调整食材、人数和餐次，不会自动扣减冰箱库存。</p>
          <div class="modal-actions"><button class="btn btn-dark half" @click="prepVisible = false">继续挑选</button><button class="btn btn-primary half" :disabled="!prepGroups.eligible.length" @click="goCook">确认并去烹饪（{{ prepGroups.eligible.length }}）</button></div>
        </div>
      </div>
    </div>
  </div>
</template>
