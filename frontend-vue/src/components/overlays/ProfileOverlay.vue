<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { store, closeOverlay, NUTRIENT_ROWS } from '../../store'
import {
  loadHome,
  loadProfile,
  saveProfile,
  loadMemories,
  createMemory,
  updateMemory,
  deleteMemory,
} from '../../api'
import { toast } from '../../ui'

const GOALS = [
  { value: 'balanced', icon: '🥗', label: '均衡膳食', desc: '营养均衡，维持健康状态' },
  { value: 'fat_loss', icon: '🔥', label: '科学减脂', desc: '热量缺口，提高蛋白摄入' },
  { value: 'sugar_control', icon: '🩸', label: '控糖稳糖', desc: '控制升糖，稳定血糖波动' },
  { value: 'three_highs', icon: '❤️', label: '三高管理', desc: '低盐低脂，呵护心血管' },
  { value: 'pregnancy', icon: '🤰', label: '备孕/孕期', desc: '补充叶酸与关键营养' },
]
const ACTIVITIES = [
  { value: 'sedentary', icon: '🪑', label: '久坐少动', desc: '几乎不运动' },
  { value: 'light', icon: '🚶', label: '轻度活动', desc: '每周 1-3 次轻运动' },
  { value: 'moderate', icon: '🏃', label: '中度活动', desc: '每周 3-5 次运动' },
  { value: 'active', icon: '🏋️', label: '高强度运动', desc: '每周 6-7 次或体力劳动' },
]
const TAG_FIELDS = {
  allergens: {
    title: '🥜 过敏原',
    note: '（可跳过，食查查将硬拦截）',
    placeholder: '输入后回车添加，如：花生、牛奶、虾',
    presets: ['花生', '牛奶', '鸡蛋', '虾', '小麦', '大豆', '坚果'],
  },
  avoid_foods: {
    title: '🚫 个人忌口',
    note: '（可跳过）',
    placeholder: '输入后回车添加，如：香菜、动物内脏',
    presets: ['香菜', '动物内脏', '辣椒', '海鲜', '羊肉'],
  },
  preferences: {
    title: '😋 口味偏好',
    note: '（可跳过）',
    placeholder: '输入后回车添加，如：清淡、少辣',
    presets: ['清淡', '少辣', '少油', '偏甜', '爱喝汤'],
  },
}
const STEP_LABELS = ['基础信息', '目标偏好', '健康标签']
const NUTRIENT_META = {
  calories: { icon: '🔥', unit: 'kcal' },
  protein_g: { icon: '🐟', unit: 'g' },
  fat_g: { icon: '🧀', unit: 'g' },
  carbs_g: { icon: '🍞', unit: 'g' },
  fiber_g: { icon: '🥬', unit: 'g' },
}

const form = reactive({
  nickname: '',
  gender: '',
  age: '',
  height_cm: '',
  weight_kg: '',
  activity_level: 'light',
  goal: 'balanced',
  allergens: [],
  avoid_foods: [],
  preferences: [],
})
const tagInputs = reactive({ allergens: '', avoid_foods: '', preferences: '' })
const step = ref(1)
const formError = ref('')
const saving = ref(false)
const overlayEl = ref(null)

const isOnboarding = computed(() => store.onboarding)
const overlayOpen = computed(() => store.onboarding || store.overlays.profileEdit)
const goalLabel = computed(() => GOALS.find((g) => g.value === form.goal)?.label || '均衡膳食')
const targetCalories = computed(
  () => store.summary?.target?.calories || store.profile?.daily_targets?.calories || 0
)
const formBmi = computed(() => {
  const h = Number(form.height_cm) / 100
  const w = Number(form.weight_kg)
  if (!h || !w) return 0
  return Math.round((w / (h * h)) * 10) / 10
})
const bmiLabelOf = (v) => {
  if (!v) return ''
  if (v < 18.5) return '偏瘦'
  if (v < 24) return '正常'
  if (v < 28) return '超重'
  return '肥胖'
}

// 与三餐页达成率、四季周记同口径：都取后端 /nutrition/summary 的 target
const targetRows = computed(() =>
  NUTRIENT_ROWS.map(({ key, label }) => ({
    key,
    label,
    icon: NUTRIENT_META[key]?.icon || '',
    val: store.summary?.target?.[key] ?? store.profile?.daily_targets?.[key] ?? 0,
    unit: NUTRIENT_META[key]?.unit || '',
  }))
)

const resetTagInputs = () => {
  Object.keys(tagInputs).forEach((k) => (tagInputs[k] = ''))
}

const syncFromStore = () => {
  const p = store.profile
  if (!p) return
  form.nickname = p.nickname || ''
  form.gender = p.gender || 'female'
  form.age = p.age ?? ''
  form.height_cm = p.height_cm ?? ''
  form.weight_kg = p.weight_kg ?? ''
  form.activity_level = p.activity_level || 'light'
  form.goal = p.goal || 'balanced'
  form.allergens = [...(p.allergens || [])]
  form.avoid_foods = [...(p.avoid_foods || [])]
  form.preferences = [...(p.preferences || [])]
  resetTagInputs()
}

// 首次填写不预填默认身高体重，引导用户主动输入真实数据
const resetOnboardingForm = async () => {
  if (!store.profile) await loadProfile()
  step.value = 1
  formError.value = ''
  form.nickname = store.profile?.nickname || store.user?.nickname || ''
  form.gender = ''
  form.age = ''
  form.height_cm = ''
  form.weight_kg = ''
  form.activity_level = 'light'
  form.goal = 'balanced'
  form.allergens = []
  form.avoid_foods = []
  form.preferences = []
  resetTagInputs()
  await nextTick()
  overlayEl.value?.scrollTo?.(0, 0)
}

const scrollTop = async () => {
  await nextTick()
  overlayEl.value?.scrollTo?.({ top: 0, behavior: 'smooth' })
}

watch(
  () => [store.overlays.profileEdit, store.onboarding],
  async ([editOpen, onboard]) => {
    if (onboard) {
      if (store.overlays.profileEdit) store.overlays.profileEdit = false
      await resetOnboardingForm()
      return
    }
    if (editOpen) {
      // 档案和首页目标都以服务端为准，打开时重拉，避免沿用启动时的旧缓存
      await Promise.all([loadProfile(), loadHome(), loadMemoryList()])
      syncFromStore()
      formError.value = ''
      step.value = 1
    }
  }
)

const validateBasics = () => {
  if (!form.gender) return '请选择性别'
  const age = Number(form.age)
  if (String(form.age).trim() === '' || !Number.isFinite(age) || age < 10 || age > 100) {
    return '请输入 10-100 之间的年龄'
  }
  const h = Number(form.height_cm)
  if (String(form.height_cm).trim() === '' || !Number.isFinite(h) || h < 100 || h > 230) {
    return '请输入 100-230 cm 之间的身高'
  }
  const w = Number(form.weight_kg)
  if (String(form.weight_kg).trim() === '' || !Number.isFinite(w) || w < 30 || w > 220) {
    return '请输入 30-220 kg 之间的体重'
  }
  return ''
}

const nextStep = async () => {
  if (step.value === 1) {
    const err = validateBasics()
    if (err) {
      formError.value = err
      toast(err)
      return
    }
  }
  formError.value = ''
  step.value += 1
  await scrollTop()
}
const prevStep = async () => {
  formError.value = ''
  step.value = Math.max(1, step.value - 1)
  await scrollTop()
}

const addTag = (field) => {
  const raw = tagInputs[field]
  const parts = String(raw || '')
    .split(/[、,，;；\s]+/)
    .map((s) => s.trim())
    .filter(Boolean)
  parts.forEach((p) => {
    if (!form[field].includes(p)) form[field].push(p)
  })
  tagInputs[field] = ''
}
const removeTag = (field, tag) => {
  form[field] = form[field].filter((t) => t !== tag)
}
const toggleTag = (field, tag) => {
  if (form[field].includes(tag)) removeTag(field, tag)
  else form[field] = [...form[field], tag]
}
const onTagBackspace = (field, e) => {
  if (e.key === 'Backspace' && !tagInputs[field] && form[field].length) {
    form[field] = form[field].slice(0, -1)
  }
}

const buildPayload = () => ({
  nickname: form.nickname.trim() || store.user?.nickname || '膳识家用户',
  gender: form.gender || 'female',
  age: Number(form.age),
  height_cm: Number(form.height_cm),
  weight_kg: Number(form.weight_kg),
  activity_level: form.activity_level,
  goal: form.goal,
  allergens: form.allergens,
  avoid_foods: form.avoid_foods,
  preferences: form.preferences,
})

const onSave = async () => {
  // 先把未回车的标签录入
  Object.keys(TAG_FIELDS).forEach((f) => addTag(f))
  const err = validateBasics()
  if (err) {
    formError.value = err
    toast(err)
    if (isOnboarding.value) await scrollTop()
    return
  }
  formError.value = ''
  saving.value = true
  const res = await saveProfile(buildPayload())
  saving.value = false
  if (res?.code === 0) {
    if (isOnboarding.value) {
      store.onboarding = false
      store.overlays.profileEdit = false
      toast('个人信息已保存，已为你生成专属营养目标')
      await loadHome()
    } else {
      toast('健康档案已更新，营养目标已重算')
      closeOverlay('profileEdit')
    }
  } else {
    formError.value = res?.message || '保存失败，请重试'
    toast(res?.message || '保存失败')
  }
}

// ---- 长期记忆（Hermes 式有界双通道）：USER=用户偏好/忌口，MEMORY=Agent 笔记/习惯 ----
const memories = ref([])
const memUsage = ref({})
const memTarget = ref('user')
const memKind = ref('taste')
const memContent = ref('')
const memSaving = ref(false)
const editingId = ref(null)

const loadMemoryList = async () => {
  const res = await loadMemories()
  if (res?.code === 0 && res.data) {
    memories.value = res.data.entries || []
    memUsage.value = res.data.usage || {}
  } else if (res && !res.offline && res.code !== 0) {
    memories.value = []
  }
}

watch(memTarget, (target) => {
  // 通道切换时给一个常用默认类别，用户仍可手动改
  if (target === 'user') memKind.value = 'taste'
  else memKind.value = 'habit'
})

const targetLabel = (t) => (t === 'user' ? '用户偏好' : 'Agent 笔记')
const kindLabel = (k) => ({ taste: '口味', avoid: '忌口', habit: '习惯', other: '其他' }[k] || k)
const usageText = (target) => {
  const u = memUsage.value?.[target]
  return u ? `${u.chars}/${u.limit} 字符（${u.percent}%）` : ''
}

const resetMemoryForm = () => {
  editingId.value = null
  memContent.value = ''
  memTarget.value = 'user'
  memKind.value = 'taste'
}

const onSaveMemory = async () => {
  const content = memContent.value.trim()
  if (!content) {
    toast('请填写记忆内容')
    return
  }
  memSaving.value = true
  const payload = { target: memTarget.value, kind: memKind.value, content }
  const res = editingId.value
    ? await updateMemory(editingId.value, payload)
    : await createMemory(payload)
  memSaving.value = false
  if (res?.code === 0) {
    toast(editingId.value ? '记忆已更新，新会话生效' : '记忆已添加，新会话生效')
    if (res.data) {
      memories.value = res.data.entries || []
      memUsage.value = res.data.usage || {}
    } else {
      await loadMemoryList()
    }
    resetMemoryForm()
  } else {
    toast(res?.message || '保存记忆失败')
  }
}

const onEditMemory = (entry) => {
  editingId.value = entry.id
  memTarget.value = entry.target || 'memory'
  memKind.value = entry.kind || 'other'
  memContent.value = entry.content || ''
}

const onDeleteMemory = async (entry) => {
  if (!window.confirm(`确定删除这条记忆吗？\n${entry.content}`)) return
  const res = await deleteMemory(entry.id)
  if (res?.code === 0) {
    toast('记忆已删除，新会话生效')
    if (res.data) {
      memories.value = res.data.entries || []
      memUsage.value = res.data.usage || {}
    } else {
      await loadMemoryList()
    }
    if (editingId.value === entry.id) resetMemoryForm()
  } else {
    toast(res?.message || '删除记忆失败')
  }
}
</script>

<template>
  <div class="overlay feature pf-overlay" :class="{ open: overlayOpen }" ref="overlayEl">
    <div class="feature-panel pf-panel">
      <!-- ===== 首次填写引导（强制完成，无返回/关闭） ===== -->
      <template v-if="isOnboarding">
        <div class="pf-onboard-hero">
          <div class="pf-onboard-badge">首次使用 · 完善个人信息</div>
          <div class="pf-onboard-title">欢迎来到膳识家 🥝</div>
          <div class="pf-onboard-sub">花 30 秒填写基础信息，为你定制专属每日营养目标</div>
          <div class="pf-steps">
            <div
              class="pf-step"
              v-for="(label, i) in STEP_LABELS"
              :key="label"
              :class="{ on: step >= i + 1, cur: step === i + 1 }"
            >
              <span class="pf-step-dot">{{ step > i + 1 ? '✓' : i + 1 }}</span>
              <span class="pf-step-label">{{ label }}</span>
            </div>
          </div>
        </div>
        <div class="f-body pf-body">
          <!-- 第 1 步：基础信息 -->
          <section class="card pf-card" v-if="step === 1">
            <div class="card-title">🙋 基础信息</div>
            <label class="pf-field">
              <span>昵称</span>
              <input class="pf-input" v-model="form.nickname" maxlength="20" placeholder="怎么称呼你（选填）">
            </label>
            <div class="pf-field">
              <span>性别 <i class="pf-required">*</i></span>
              <div class="pf-gender-row">
                <button
                  type="button"
                  class="pf-gender"
                  :class="{ on: form.gender === 'female' }"
                  @click="form.gender = 'female'"
                >👩 女</button>
                <button
                  type="button"
                  class="pf-gender"
                  :class="{ on: form.gender === 'male' }"
                  @click="form.gender = 'male'"
                >👨 男</button>
              </div>
            </div>
            <div class="pf-grid3">
              <label class="pf-field">
                <span>年龄 <i class="pf-required">*</i></span>
                <div class="pf-input-unit">
                  <input class="pf-input" type="number" inputmode="numeric" v-model="form.age" placeholder="28">
                  <i>岁</i>
                </div>
              </label>
              <label class="pf-field">
                <span>身高 <i class="pf-required">*</i></span>
                <div class="pf-input-unit">
                  <input class="pf-input" type="number" inputmode="decimal" v-model="form.height_cm" placeholder="165">
                  <i>cm</i>
                </div>
              </label>
              <label class="pf-field">
                <span>体重 <i class="pf-required">*</i></span>
                <div class="pf-input-unit">
                  <input class="pf-input" type="number" inputmode="decimal" v-model="form.weight_kg" placeholder="58">
                  <i>kg</i>
                </div>
              </label>
            </div>
            <div class="pf-bmi-tip" v-if="formBmi">
              当前 BMI <b>{{ formBmi }}</b> · {{ bmiLabelOf(formBmi) }}
            </div>
            <p class="pf-hint">身高、体重、年龄用于计算基础代谢与每日热量目标，后续可在健康档案中随时修改。</p>
          </section>

          <!-- 第 2 步：目标偏好 -->
          <template v-else-if="step === 2">
            <section class="card pf-card">
              <div class="card-title">🏃 活动强度</div>
              <div class="pf-option-list">
                <button
                  type="button"
                  class="pf-option"
                  v-for="a in ACTIVITIES"
                  :key="a.value"
                  :class="{ on: form.activity_level === a.value }"
                  @click="form.activity_level = a.value"
                >
                  <span class="pf-option-icon">{{ a.icon }}</span>
                  <span class="pf-option-main"><b>{{ a.label }}</b><small>{{ a.desc }}</small></span>
                  <span class="pf-radio"></span>
                </button>
              </div>
            </section>
            <section class="card pf-card">
              <div class="card-title">🎯 饮食目标</div>
              <div class="pf-goal-grid">
                <button
                  type="button"
                  class="pf-goal"
                  v-for="g in GOALS"
                  :key="g.value"
                  :class="{ on: form.goal === g.value }"
                  @click="form.goal = g.value"
                >
                  <span class="pf-goal-icon">{{ g.icon }}</span>
                  <b>{{ g.label }}</b>
                  <small>{{ g.desc }}</small>
                </button>
              </div>
            </section>
          </template>

          <!-- 第 3 步：健康标签 -->
          <template v-else>
            <section class="card pf-card" v-for="(meta, field) in TAG_FIELDS" :key="field">
              <div class="card-title">{{ meta.title }} <small class="pf-optional">{{ meta.note }}</small></div>
              <div class="pf-tags">
                <span class="pf-tag" v-for="t in form[field]" :key="t">{{ t }}<i @click="removeTag(field, t)">×</i></span>
                <input
                  class="pf-tag-input"
                  v-model="tagInputs[field]"
                  :placeholder="meta.placeholder"
                  @keydown.enter.prevent="addTag(field)"
                  @keydown.delete="onTagBackspace(field, $event)"
                  @blur="addTag(field)"
                >
              </div>
              <div class="pf-preset-row">
                <button
                  type="button"
                  class="pf-preset"
                  v-for="t in meta.presets"
                  :key="t"
                  :class="{ on: form[field].includes(t) }"
                  @click="toggleTag(field, t)"
                >{{ t }}</button>
              </div>
            </section>
            <div class="pf-privacy">🔒 你的健康信息仅用于生成营养目标与个性化建议，可随时在「健康档案」中修改。</div>
          </template>

          <div class="pf-err" v-if="formError">{{ formError }}</div>
          <div class="pf-onboard-actions">
            <button v-if="step > 1" class="btn btn-dark half" :disabled="saving" @click="prevStep">上一步</button>
            <button v-if="step < 3" class="btn btn-primary" :class="{ half: step > 1 }" @click="nextStep">下一步</button>
            <button v-else class="btn btn-primary half" :disabled="saving" @click="onSave">
              {{ saving ? '保存中...' : '完成并生成营养目标' }}
            </button>
          </div>
          <div class="pf-onboard-step-tip" v-if="step < 3">第 {{ step }} / 3 步 · 完善后即可开始使用</div>
        </div>
      </template>

      <!-- ===== 健康档案编辑 ===== -->
      <template v-else>
        <div class="f-hero pf-hero-edit">
          <div class="f-back" @click="closeOverlay('profileEdit')">←</div>
          <div class="f-title">健康档案</div>
          <div class="pf-archive-summary" v-if="store.profile">
            <div class="pf-summary-main">
              <div class="pf-summary-avatar">{{ store.user?.avatar || '🥬' }}</div>
              <div>
                <div class="pf-summary-name">{{ store.user?.nickname || '膳识家用户' }}</div>
                <div class="pf-summary-sub">{{ goalLabel }} · 目标 {{ targetCalories || '—' }} kcal/天</div>
              </div>
            </div>
            <div class="pf-summary-bmi">
              <b>{{ formBmi || '--' }}</b>
              <span>BMI{{ formBmi ? ' · ' + bmiLabelOf(formBmi) : '' }}</span>
            </div>
          </div>
        </div>

        <div class="f-body pf-body">
          <section class="card pf-card" v-if="store.profile?.daily_targets">
            <div class="card-title">📊 每日营养目标</div>
            <div class="pf-meta-row">
              <span>基础代谢 <b>{{ store.profile.daily_targets.bmr }}</b> kcal</span>
              <span>日常消耗 <b>{{ store.profile.daily_targets.tdee }}</b> kcal</span>
            </div>
            <div class="pf-target-grid">
              <div class="pf-target" v-for="r in targetRows" :key="r.key" :data-n="r.key">
                <span class="pf-target-label">{{ r.icon }} {{ r.label }}</span>
                <b>{{ r.val }}</b><i>{{ r.unit }}</i>
              </div>
            </div>
            <p class="pf-card-note">按 Mifflin-St Jeor 公式结合身体数据与目标推算，三餐达成率与周报复盘共用这份口径。</p>
          </section>

          <section class="card pf-card">
            <div class="card-title">🙋 基础信息</div>
            <label class="pf-field">
              <span>昵称</span>
              <input class="pf-input" v-model="form.nickname" maxlength="20" placeholder="怎么称呼你">
            </label>
            <div class="pf-field">
              <span>性别</span>
              <div class="pf-gender-row">
                <button type="button" class="pf-gender" :class="{ on: form.gender === 'female' }" @click="form.gender = 'female'">👩 女</button>
                <button type="button" class="pf-gender" :class="{ on: form.gender === 'male' }" @click="form.gender = 'male'">👨 男</button>
              </div>
            </div>
            <div class="pf-grid3">
              <label class="pf-field">
                <span>年龄</span>
                <div class="pf-input-unit">
                  <input class="pf-input" type="number" inputmode="numeric" v-model="form.age">
                  <i>岁</i>
                </div>
              </label>
              <label class="pf-field">
                <span>身高</span>
                <div class="pf-input-unit">
                  <input class="pf-input" type="number" inputmode="decimal" v-model="form.height_cm">
                  <i>cm</i>
                </div>
              </label>
              <label class="pf-field">
                <span>体重</span>
                <div class="pf-input-unit">
                  <input class="pf-input" type="number" inputmode="decimal" v-model="form.weight_kg">
                  <i>kg</i>
                </div>
              </label>
            </div>
          </section>

          <section class="card pf-card">
            <div class="card-title">🏃 活动强度</div>
            <div class="pf-option-list compact">
              <button
                type="button"
                class="pf-option"
                v-for="a in ACTIVITIES"
                :key="a.value"
                :class="{ on: form.activity_level === a.value }"
                @click="form.activity_level = a.value"
              >
                <span class="pf-option-icon">{{ a.icon }}</span>
                <span class="pf-option-main"><b>{{ a.label }}</b><small>{{ a.desc }}</small></span>
                <span class="pf-radio"></span>
              </button>
            </div>
          </section>

          <section class="card pf-card">
            <div class="card-title">🎯 饮食目标</div>
            <div class="pf-goal-grid">
              <button
                type="button"
                class="pf-goal"
                v-for="g in GOALS"
                :key="g.value"
                :class="{ on: form.goal === g.value }"
                @click="form.goal = g.value"
              >
                <span class="pf-goal-icon">{{ g.icon }}</span>
                <b>{{ g.label }}</b>
                <small>{{ g.desc }}</small>
              </button>
            </div>
          </section>

          <section class="card pf-card">
            <div class="card-title">🏷️ 健康标签</div>
            <div class="pf-tag-block" v-for="(meta, field) in TAG_FIELDS" :key="field">
              <div class="pf-tag-title">{{ meta.title }} <small class="pf-optional">{{ meta.note }}</small></div>
              <div class="pf-tags">
                <span class="pf-tag" v-for="t in form[field]" :key="t">{{ t }}<i @click="removeTag(field, t)">×</i></span>
                <input
                  class="pf-tag-input"
                  v-model="tagInputs[field]"
                  :placeholder="meta.placeholder"
                  @keydown.enter.prevent="addTag(field)"
                  @keydown.delete="onTagBackspace(field, $event)"
                  @blur="addTag(field)"
                >
              </div>
              <div class="pf-preset-row">
                <button
                  type="button"
                  class="pf-preset"
                  v-for="t in meta.presets"
                  :key="t"
                  :class="{ on: form[field].includes(t) }"
                  @click="toggleTag(field, t)"
                >{{ t }}</button>
              </div>
            </div>
          </section>

          <section class="card pf-card">
            <div class="card-title">🧠 长期记忆</div>
            <p class="pf-card-note" style="margin-bottom:8px">
              助手会记住稳定偏好、忌口和习惯；记忆在会话开始时注入，当前对话沿用旧快照，<b>新会话生效</b>。
            </p>
            <div class="pf-mem-usage">
              <span>用户偏好：{{ usageText('user') || '0 字符' }}</span>
              <span>Agent 笔记：{{ usageText('memory') || '0 字符' }}</span>
            </div>
            <p class="pf-empty" v-if="!memories.length">暂无长期记忆</p>
            <div v-for="m in memories" :key="m.id" class="pf-mem-item">
              <div class="pf-mem-text">
                <span class="pf-mem-tag">[{{ targetLabel(m.target) }}·{{ kindLabel(m.kind) }}]</span>
                {{ m.content }}
              </div>
              <div class="pf-mem-ops">
                <button class="pf-mini-btn" @click="onEditMemory(m)">编辑</button>
                <button class="pf-mini-btn danger" @click="onDeleteMemory(m)">删除</button>
              </div>
            </div>
            <div class="pf-mem-form">
              <div class="pf-mem-selects">
                <label class="pf-field">
                  <span>通道</span>
                  <select class="pf-input" v-model="memTarget">
                    <option value="user">用户偏好（USER）</option>
                    <option value="memory">Agent 笔记（MEMORY）</option>
                  </select>
                </label>
                <label class="pf-field">
                  <span>类别</span>
                  <select class="pf-input" v-model="memKind">
                    <option value="taste">口味</option>
                    <option value="avoid">忌口</option>
                    <option value="habit">习惯</option>
                    <option value="other">其他</option>
                  </select>
                </label>
              </div>
              <label class="pf-field">
                <span>内容</span>
                <input class="pf-input" v-model="memContent" maxlength="500" placeholder="例如：喜欢清淡、不吃香菜">
              </label>
              <div class="pf-mem-actions">
                <button class="btn btn-primary half pf-mem-save" :disabled="memSaving" @click="onSaveMemory">
                  {{ memSaving ? '保存中...' : editingId ? '更新记忆' : '添加记忆' }}
                </button>
                <button v-if="editingId" class="btn btn-dark half pf-mem-save" @click="resetMemoryForm">取消编辑</button>
              </div>
            </div>
          </section>

          <div class="pf-err" v-if="formError">{{ formError }}</div>
          <div class="pf-save-dock">
            <button class="btn btn-primary" :disabled="saving" @click="onSave">
              {{ saving ? '保存中...' : '保存并重算营养目标' }}
            </button>
          </div>
        </div>
      </template>
    </div>
  </div>
</template>
