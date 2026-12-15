<script setup>
import { ref, computed, watch } from 'vue'
import { store, setStep, closeOverlay, STATE_LABEL } from '../../store'
import { loadFridge, deleteFridgeItem, post, recipeListHtml, localDate, compressImage, safeJson, API_BASE } from '../../api'
import { toast } from '../../ui'

const fridge = ref({ items: [], counts: {} })
const searchKw = ref('')
const recipesHtml = ref('')
const recipesVisible = ref(false)

// 表单
const fName = ref(''), fAlias = ref(''), fCat = ref('蔬菜'), fLoc = ref('冷藏')
const fProd = ref(''), fShelf = ref(7), fExp = ref(''), fNote = ref('')
const addedDate = ref('')

const loadData = async () => { fridge.value = await loadFridge() }

watch(() => store.overlays.fridge, (open) => { if (open) loadData() })

const filteredItems = computed(() => {
  const kw = searchKw.value.trim()
  const items = fridge.value.items || []
  if (!kw) return items
  return items.filter((it) => `${it.name} ${it.quantity} ${it.location}`.includes(kw))
})
const countChips = computed(() =>
  ['expired', 'expiring', 'soon', 'fresh']
    .filter((s) => fridge.value.counts?.[s])
    .map((s) => ({ state: s, label: STATE_LABEL[s], count: fridge.value.counts[s] }))
)
const urgent = computed(() => (fridge.value.counts?.expired || 0) + (fridge.value.counts?.expiring || 0))
const hasItems = computed(() => (fridge.value.items || []).length > 0)

const deleteItem = async (id) => { await deleteFridgeItem(id); loadData() }

// 勾选（全选 / 单条）：原版是纯静态 checkbox，点了没有任何状态
const checked = ref([])
const toggleOne = (id) => {
  const i = checked.value.indexOf(id)
  if (i >= 0) checked.value.splice(i, 1)
  else checked.value.push(id)
}
const allChecked = computed(
  () => filteredItems.value.length > 0 && checked.value.length === filteredItems.value.length
)
const toggleAll = () => {
  checked.value = allChecked.value ? [] : filteredItems.value.map((it) => it.id)
}

const goManual = () => {
  setStep('fridge', 'form')
  const today = localDate()
  addedDate.value = today
  fProd.value = today
  fShelf.value = 7
  const d = new Date(Date.now() + 7 * 864e5)
  fExp.value = localDate(d)
}
const updateExp = () => {
  const d = new Date(fProd.value || Date.now())
  d.setDate(d.getDate() + parseInt(fShelf.value || 0))
  fExp.value = localDate(d)
}
// 拍照识别：识别出食材后后端直接批量入库，回来刷新列表即可
const onPhoto = async (e) => {
  if (!e.target.files.length) return
  toast('正在识别食材…')
  const fd = new FormData()
  fd.append('image', await compressImage(e.target.files[0]))
  const d = await safeJson(`${API_BASE}/fridge/recognize`, { method: 'POST', body: fd })
  e.target.value = ''
  if (d?.code === 0) {
    await loadData()
    setStep('fridge', 'main')
    toast(`已识别 ${d.data.count} 件食材入库`)
  } else {
    toast(d?.message || '识别失败，可改用手动录入')
  }
}
const saveFridge = async () => {
  const name = fName.value.trim()
  if (!name) return toast('请填写食材名称')
  const payload = {
    name, quantity: fNote.value || '1 份', location: fLoc.value,
    expiry_date: fExp.value, category: fCat.value,
  }
  const d = await post('/fridge/ingredients', payload)
  if (d?.code !== 0) return toast(d?.message || '保存失败，请重试')
  await loadData()
  fName.value = ''
  setStep('fridge', 'main')
}
const clearStock = async () => {
  recipesVisible.value = true
  recipesHtml.value = '<div class="f-loading">🥝 正在根据临期食材想菜谱…</div>'
  const d = await post('/fridge/clear-stock-recipes')
  recipesHtml.value =
    d?.code === 0 ? recipeListHtml(d.data) : `<div class="f-empty">${d?.message || '菜谱生成失败，请重试'}</div>`
}
</script>

<template>
  <div class="overlay feature" :class="{ open: store.overlays.fridge }">
    <div class="feature-panel">
      <!-- 步骤1：主页 -->
      <div class="fstep" v-show="store.steps.fridge === 'main'">
        <div class="f-hero">
          <div class="f-back" @click="closeOverlay('fridge')">←</div>
          <div class="f-title">冰箱管家</div>
          <div class="hero-row">
            <div class="f-desc big">作为你的食材管家，我可以帮你归置食材、提醒过期、提供食用和做菜建议哦。要记得吃得新鲜哦！</div>
            <div class="hero-art">🥝🧊</div>
          </div>
        </div>
        <div class="f-body">
          <div class="f-search"><input v-model="searchKw" placeholder="搜索冰箱里的食材..."><span>🔍</span></div>
          <div class="f-toolbar">
            <label class="f-check"><input type="checkbox" :checked="allChecked" :disabled="!filteredItems.length" @change="toggleAll"> 全选</label>
          </div>
          <div class="f-counts">
            <span v-for="c in countChips" :key="c.state" :class="c.state">{{ c.label }} {{ c.count }}</span>
          </div>
          <div class="f-list">
            <div class="f-item" v-for="it in filteredItems" :key="it.id">
              <input type="checkbox" :checked="checked.includes(it.id)" @change="toggleOne(it.id)">
              <span><b>{{ it.name }}</b> {{ it.quantity }} · {{ it.location }}</span>
              <span class="fi-state" :class="it.state">{{ STATE_LABEL[it.state] }} · 剩{{ it.days_left }}天</span>
              <span class="fi-del" @click="deleteItem(it.id)">✕</span>
            </div>
          </div>
          <div class="f-empty" v-show="!hasItems">🧊 冰箱空空如也，快去添加点食材吧！</div>
          <div class="f-footbtns">
            <button class="btn btn-dark half" @click="setStep('fridge', 'photo')">+ 新增食材</button>
            <button class="btn btn-primary half" @click="clearStock">备菜单（临期 <b>{{ urgent }}</b>）</button>
          </div>
          <div class="f-recipes" v-show="recipesVisible" v-html="recipesHtml"></div>
        </div>
      </div>

      <!-- 步骤2：拍照引导 -->
      <div class="fstep" v-show="store.steps.fridge === 'photo'">
        <div class="f-hero">
          <div class="f-back" @click="setStep('fridge', 'main')">←</div>
          <div class="hero-row"><div class="f-desc big">请拍摄【1 件食品】的图片，支持多图。建议顺序：①正面完整图、②生产日期信息和保质期</div><div class="hero-art">🥝</div></div>
        </div>
        <div class="f-body">
          <label class="camera-btn"><input type="file" accept="image/*" hidden @change="onPhoto">📷 拍照/上传</label>
          <div class="sample-row">
            <div class="sample"><div class="sample-img">🥚</div><div class="sample-label">尽量拍到食品的正面整体哦</div></div>
            <div class="sample"><div class="sample-img">📅</div><div class="sample-label">如有生产/保质期也要拍到哦</div></div>
          </div>
          <button class="btn btn-primary" style="margin-top:20px" @click="goManual">手动录入</button>
        </div>
      </div>

      <!-- 步骤3：手动录入表单 -->
      <div class="fstep" v-show="store.steps.fridge === 'form'">
        <div class="f-hero"><div class="f-back" @click="setStep('fridge', 'photo')">←</div><div class="f-title">手动录入食材</div></div>
        <div class="f-body">
          <div class="form-card">
            <div class="form-row"><span>食材名称</span><input v-model="fName" placeholder="请输入食材名称"></div>
            <div class="form-row"><span>别名</span><input v-model="fAlias" placeholder="可选"></div>
            <div class="form-row"><span>食材类型</span>
              <select v-model="fCat"><option>蔬菜</option><option>谷薯</option><option>肉蛋</option><option>水果</option><option>豆奶</option><option>其他</option></select>
            </div>
            <div class="form-row"><span>存放位置</span>
              <select v-model="fLoc"><option>冷藏</option><option>冷冻</option><option>常温</option></select>
            </div>
            <div class="form-row"><span>录入时间</span><b>{{ addedDate }}</b></div>
            <div class="form-row"><span>生产日期</span><input v-model="fProd" type="date"></div>
            <div class="form-row"><span>保质期(天)</span><input v-model.number="fShelf" type="number" value="7" @input="updateExp"></div>
            <div class="form-row"><span>过期日期</span><input v-model="fExp" type="date"></div>
            <div class="form-row"><span>备注</span><input v-model="fNote" placeholder="添加备注信息..."></div>
          </div>
          <button class="btn btn-primary" style="margin-top:16px" @click="saveFridge">保存</button>
          <div class="disclaimer">以上内容为AI识别信息，仅供参考</div>
        </div>
      </div>
    </div>
  </div>
</template>
