<script setup>
import { computed, reactive, ref, watch } from 'vue'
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

const form = reactive({
  nickname: '',
  gender: 'female',
  age: 28,
  height_cm: 165,
  weight_kg: 58,
  activity_level: 'light',
  goal: 'balanced',
  allergensText: '',
  avoidText: '',
  prefText: '',
})
const saving = ref(false)

// 长期记忆（Hermes 式有界双通道）：USER=用户偏好/忌口，MEMORY=Agent 笔记/习惯
const memories = ref([])
const memUsage = ref({})
const memTarget = ref('user')
const memKind = ref('taste')
const memContent = ref('')
const memSaving = ref(false)
const editingId = ref(null)

// 与三餐页达成率、四季周记同口径：都取后端 /nutrition/summary 的 target
const targetRows = computed(() =>
  NUTRIENT_ROWS.map(({ key, label, unit }) => ({ label, val: `${store.summary?.target?.[key] ?? 0} ${unit}` }))
)

const syncFromStore = () => {
  const p = store.profile
  if (!p) return
  form.nickname = p.nickname || ''
  form.gender = p.gender || 'female'
  form.age = p.age || 28
  form.height_cm = p.height_cm || 165
  form.weight_kg = p.weight_kg || 58
  form.activity_level = p.activity_level || 'light'
  form.goal = p.goal || 'balanced'
  form.allergensText = (p.allergens || []).join('、')
  form.avoidText = (p.avoid_foods || []).join('、')
  form.prefText = (p.preferences || []).join('、')
}

const loadMemoryList = async () => {
  const res = await loadMemories()
  if (res?.code === 0 && res.data) {
    memories.value = res.data.entries || []
    memUsage.value = res.data.usage || {}
  } else if (res && !res.offline && res.code !== 0) {
    memories.value = []
  }
}

watch(
  () => store.overlays.profileEdit,
  async (open) => {
    if (open) {
      // 档案和首页目标都以服务端为准，打开时重拉，避免沿用启动时的旧缓存
      await Promise.all([loadProfile(), loadHome(), loadMemoryList()])
      syncFromStore()
    }
  }
)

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

const splitList = (s) => s.split(/[、,，\s]+/).map((x) => x.trim()).filter(Boolean)

const onSave = async () => {
  saving.value = true
  const res = await saveProfile({
    nickname: form.nickname || undefined,
    gender: form.gender,
    age: Number(form.age),
    height_cm: Number(form.height_cm),
    weight_kg: Number(form.weight_kg),
    activity_level: form.activity_level,
    goal: form.goal,
    allergens: splitList(form.allergensText),
    avoid_foods: splitList(form.avoidText),
    preferences: splitList(form.prefText),
  })
  saving.value = false
  if (res?.code === 0) {
    toast('健康档案已更新，营养目标已重算')
    closeOverlay('profileEdit')
  } else {
    toast(res?.message || '保存失败')
  }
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
  <div class="overlay feature" :class="{ open: store.overlays.profileEdit }">
    <div class="feature-panel">
      <div class="f-hero">
        <div class="f-back" @click="closeOverlay('profileEdit')">←</div>
        <div class="f-title">个人健康档案</div>
      </div>
      <div class="f-body">
      <section class="card" v-if="store.profile?.daily_targets">
        <div class="card-title">📊 当前每日营养目标</div>
        <p class="muted">
          BMR {{ store.profile.daily_targets.bmr }} kcal · TDEE {{ store.profile.daily_targets.tdee }} kcal，
          按你的身体数据与目标推算的日常消耗。
        </p>
        <div style="margin-top:8px">
          <div class="ex-item" v-for="r in targetRows" :key="r.label">
            <span>{{ r.label }}</span><div><b>{{ r.val }}</b></div>
          </div>
        </div>
        <p class="muted" style="margin-top:8px">这份目标和三餐页的达成率、四季周记的复盘用的是同一套口径。</p>
      </section>

      <section class="card">
        <div class="card-title">📋 基础身体与目标</div>
        <div style="display:flex;flex-direction:column;gap:10px">
          <label>昵称 <input class="input" v-model="form.nickname" /></label>
          <label>性别
            <select class="input" v-model="form.gender">
              <option value="female">女</option>
              <option value="male">男</option>
            </select>
          </label>
          <div style="display:flex;gap:8px">
            <label style="flex:1">年龄 <input class="input" type="number" v-model="form.age" /></label>
            <label style="flex:1">身高(cm) <input class="input" type="number" v-model="form.height_cm" /></label>
            <label style="flex:1">体重(kg) <input class="input" type="number" v-model="form.weight_kg" /></label>
          </div>
          <label>活动强度
            <select class="input" v-model="form.activity_level">
              <option value="sedentary">久坐少动</option>
              <option value="light">轻度活动（每周1-3次）</option>
              <option value="moderate">中度活动（每周3-5次）</option>
              <option value="active">高强度运动</option>
            </select>
          </label>
          <label>饮食目标
            <select class="input" v-model="form.goal">
              <option value="balanced">均衡膳食</option>
              <option value="fat_loss">科学减脂</option>
              <option value="sugar_control">控糖稳糖</option>
              <option value="three_highs">三高管理</option>
              <option value="pregnancy">备孕/孕期营养</option>
            </select>
          </label>
          <label>过敏原（顿号/逗号分隔，食查查将硬拦截）
            <input class="input" v-model="form.allergensText" placeholder="例如：花生、牛奶、虾" />
          </label>
          <label>个人忌口
            <input class="input" v-model="form.avoidText" placeholder="例如：香菜、动物内脏" />
          </label>
          <label>口味偏好
            <input class="input" v-model="form.prefText" placeholder="例如：清淡、少辣" />
          </label>
        </div>
        <button class="btn btn-primary" style="margin-top:14px" :disabled="saving" @click="onSave">
          {{ saving ? '保存中...' : '保存并重算目标' }}
        </button>
      </section>

      <section class="card">
        <div class="card-title">🧠 长期记忆</div>
        <p class="muted" style="margin-bottom:8px">
          助手会记住稳定偏好、忌口和习惯；记忆在会话开始时注入，当前对话沿用旧快照，<b>新会话生效</b>。
        </p>
        <div style="display:flex;gap:12px;flex-wrap:wrap;margin-bottom:10px" class="muted">
          <span>用户偏好：{{ usageText('user') || '0 字符' }}</span>
          <span>Agent 笔记：{{ usageText('memory') || '0 字符' }}</span>
        </div>
        <p class="muted" v-if="!memories.length">暂无长期记忆</p>
        <div v-for="m in memories" :key="m.id" class="ex-item" style="align-items:flex-start;gap:8px">
          <div style="flex:1">
            <span class="muted">[{{ targetLabel(m.target) }}·{{ kindLabel(m.kind) }}]</span>
            {{ m.content }}
          </div>
          <div style="display:flex;gap:6px">
            <button class="btn" style="padding:4px 8px" @click="onEditMemory(m)">编辑</button>
            <button class="btn" style="padding:4px 8px" @click="onDeleteMemory(m)">删除</button>
          </div>
        </div>
        <div style="display:flex;flex-direction:column;gap:8px;margin-top:12px">
          <div style="display:flex;gap:8px">
            <label style="flex:1">通道
              <select class="input" v-model="memTarget">
                <option value="user">用户偏好（USER）</option>
                <option value="memory">Agent 笔记（MEMORY）</option>
              </select>
            </label>
            <label style="flex:1">类别
              <select class="input" v-model="memKind">
                <option value="taste">口味 taste</option>
                <option value="avoid">忌口 avoid</option>
                <option value="habit">习惯 habit</option>
                <option value="other">其他 other</option>
              </select>
            </label>
          </div>
          <label>内容
            <input class="input" v-model="memContent" maxlength="500" placeholder="例如：喜欢清淡、不吃香菜" />
          </label>
          <div style="display:flex;gap:8px">
            <button class="btn btn-primary" :disabled="memSaving" @click="onSaveMemory">
              {{ memSaving ? '保存中...' : editingId ? '更新记忆' : '添加记忆' }}
            </button>
            <button class="btn" v-if="editingId" @click="resetMemoryForm">取消编辑</button>
          </div>
        </div>
      </section>
      </div>
    </div>
  </div>
</template>
